"use strict";
(() => {
  const box = document.getElementById("hr-progress");
  if (!box) return;
  const line = box.querySelector("p"), bar = box.querySelector("progress");
  const started = Date.now();
  async function refresh() {
    try {
      const response = await fetch(box.dataset.url, {headers:{Accept:"application/json"}});
      if (!response.ok || !response.headers.get("content-type")?.includes("application/json")) {
        line.textContent = "Progress is unavailable. Reload the page to check access.";
        return;
      }
      const p = await response.json();
      bar.max = Math.max(1,p.total);
      bar.value = p.written + p.failed;
      bar.hidden = !p.total;
      line.textContent = `Initial generation: ${p.state}. ${bar.value} of ${p.total} attempted; ${p.written} written, ${p.failed} failed.`;
      if (p.state === "processing" || (p.state === "ready" && box.dataset.watch === "yes" && Date.now()-started < 120000)) {
        setTimeout(refresh,2000);
      }
    } catch (error) {
      line.textContent = "Progress could not be read. Reload to try again.";
    }
  }
  refresh();
})();
