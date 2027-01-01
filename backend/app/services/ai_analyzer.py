import asyncio
from dataclasses import dataclass
import json
import logging
import time
from pathlib import Path
from typing import Generic, TypeVar

from google import genai
from google.genai import errors, types
import httpx
import httpx2
from pydantic import BaseModel

from app.config import settings
from app.models.schemas import CVAnalysis
from app.services.provider_budget import reserve_provider_attempt

PROMPTS = Path(__file__).resolve().parent.parent / "prompts"
MAX_CV_CHARS = 15000

CALL_TIMEOUT = 45
TOTAL_BUDGET = 150
ROUNDS = 2
SEED = 42

T = TypeVar("T", bound=BaseModel)
_client: genai.Client | None = None
logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class StructuredTask(Generic[T]):
    name: str
    prompt: str
    schema: type[T]


def define_task(name: str, filename: str, schema: type[T]) -> StructuredTask[T]:
    return StructuredTask(name, (PROMPTS / filename).read_text(encoding="utf-8"), schema)


def encode_context(payload: dict) -> str:
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


LEGACY_CV = define_task("legacy_cv", "analyze_cv.txt", CVAnalysis)


class AIAnalysisError(Exception):
    def __init__(self, message: str, status_code: int = 502):
        super().__init__(message)
        self.status_code = status_code


def get_client() -> genai.Client:
    global _client
    if _client is None:
        if not settings.gemini_api_key:
            raise AIAnalysisError("GEMINI_API_KEY təyin olunmayıb.", 500)
        _client = genai.Client(api_key=settings.gemini_api_key)
    return _client


def generation_config(system_prompt: str, schema: type[T], *, max_output_tokens: int | None = None):
    return types.GenerateContentConfig(
        system_instruction=system_prompt,
        response_mime_type="application/json",
        response_schema=schema,
        temperature=0.0,
        seed=SEED,
        max_output_tokens=max_output_tokens,
    )


def parse_response(response: types.GenerateContentResponse, schema: type[T]) -> T:
    result = response.parsed
    if not isinstance(result, schema):
        raise AIAnalysisError("AI cavabı gözlənilən formatda gəlmədi.", 502)
    return result


async def _call(model: str, system_prompt: str, contents: str, schema: type[T]) -> T:
    response = await get_client().aio.models.generate_content(
        model=model, contents=contents, config=generation_config(system_prompt, schema),
    )
    return parse_response(response, schema)


async def generate_structured(task: StructuredTask[T], contents: str) -> T:
    """Try each model in the fallback chain; move on at once after a timeout or provider error."""
    # Fail fast on a missing API key.
    get_client()
    chain = settings.model_chain
    dead: set[str] = set()  # models that returned 400/403/404 are skipped
    last_code: int | None = None
    deadline = time.monotonic() + TOTAL_BUDGET

    for round_no in range(ROUNDS):
        for model in chain:
            if model in dead:
                continue
            remaining = deadline - time.monotonic()
            if remaining < 8:
                break
            timeout = min(CALL_TIMEOUT, remaining)

            await reserve_provider_attempt()
            started = time.monotonic()
            try:
                result = await asyncio.wait_for(
                    _call(model, task.prompt, contents, task.schema), timeout=timeout
                )
                logger.info("Gemini OK: %s / %s (%.1f seconds)", task.name, model, time.monotonic() - started)
                return result

            except TimeoutError:
                last_code = 504
                logger.warning("Gemini timeout: %s", model)
            except (httpx.TransportError, httpx2.TransportError):
                last_code = 503
                logger.warning("Gemini connection failed: %s", model)
            except AIAnalysisError as e:  # unparseable model output
                if e.status_code != 502:
                    raise
                last_code = 502
                logger.warning("Gemini response format error: %s", model)
            except errors.APIError as e:
                last_code = e.code
                logger.warning("Gemini API error: %s (%s)", model, e.code)
                if e.code in (400, 403, 404):  # model or key problem, retrying will not help
                    dead.add(model)

        if all(model in dead for model in chain):
            break
        if round_no < ROUNDS - 1 and deadline - time.monotonic() > 10:
            await asyncio.sleep(3)
        else:
            break

    if last_code in (429, 503, 504):
        raise AIAnalysisError(
            "AI xidməti hazırda əlçatan deyil. 1–2 dəqiqə sonra yenidən cəhd et.", 503
        )
    raise AIAnalysisError(
        "AI xidməti ilə əlaqə zamanı xəta baş verdi. Model və API açarı sazlamalarını yoxla.", 502
    )


async def analyze_cv(cv_text: str) -> CVAnalysis:
    contents = encode_context({"cv": cv_text[:MAX_CV_CHARS]})
    return await generate_structured(LEGACY_CV, contents)
