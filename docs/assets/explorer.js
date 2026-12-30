(() => {
  const box = document.getElementById("explorer");
  if (!box) return;
  const target = new URL("queries.json", document.currentScript.src);
  const fields = [...box.querySelectorAll("[data-bit]")];
  const buttons = [...box.querySelectorAll("[data-panel]")];
  const output = box.querySelector("#output");
  let panel = "sql";
  function pretty(sql) {
    return sql.replace(/ (FROM|WHERE|JOIN|ORDER BY|LIMIT) /g, "\n$1 ");
  }
  async function start() {
    const response = await fetch(target);
    if (!response.ok) throw new Error("Missing SQL traces");
    const traces = await response.json();
    function draw() {
      const mask = fields.reduce((v, f) => f.checked ? v | Number(f.dataset.bit) : v, 0);
      const trace = traces[mask];
      box.querySelector("#query").textContent = trace.query;
      box.querySelector("#count").textContent = trace.sql.length === 1 ? "1 statement" : "2 statements";
      for (const button of buttons) {
        button.setAttribute("aria-pressed", String(button.dataset.panel === panel));
      }
      output.textContent = panel === "sql" ? trace.sql.map(pretty).join("\n\n") : JSON.stringify(trace.data, null, 2);
      box.querySelector("#reason").textContent = [
        mask & 2 ? "A second SELECT loads the author for both books." : "The query only reads the books table.",
        mask & 4 ? "Reading time needs the pages column, which stays private." : "The pages column stays out of the query."
      ].join(" ");
    }
    for (const field of fields) field.addEventListener("change", draw);
    for (const button of buttons) button.addEventListener("click", () => { panel = button.dataset.panel; draw(); });
    draw();
  }
  start().catch(() => { output.textContent = "Open the quick start to reproduce these queries locally."; });
})();
