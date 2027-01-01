window.kmPrintDocument = function (title, populate) {
  const frame = document.createElement("iframe");
  frame.className = "roadmap-print-frame";
  frame.title = title;
  document.body.append(frame);
  try {
    const doc = frame.contentDocument;
    doc.title = title;
    doc.documentElement.lang = document.documentElement.lang;
    const style = doc.createElement("style");
    style.textContent = "body{font:12pt system-ui;color:#111;overflow-wrap:anywhere}h2,h3{break-after:avoid}li{margin:.4em 0}p{margin:.25em 0}li.card{break-inside:avoid}@page{margin:18mm}";
    doc.head.append(style);
    const heading = doc.createElement("h1");
    heading.textContent = title;
    doc.body.append(heading);
    populate(doc);
    const printWindow = frame.contentWindow;
    printWindow.addEventListener("afterprint", () => frame.remove(), {once: true});
    printWindow.print();
  } catch (error) {
    frame.remove();
    throw error;
  }
};
