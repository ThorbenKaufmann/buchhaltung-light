// The Bluetooth/USB scanner types the code and Enter like a keyboard. This
// catches a scan wherever the focus is, so no scan field has to be tapped first.
(function () {
  const form = document.querySelector("form[data-scan]");
  const isText = el => el.tagName === "TEXTAREA" ||
    (el.tagName === "INPUT" && !["radio", "checkbox", "button", "submit"].includes(el.type));
  let buffer = "", last = 0;

  document.addEventListener("keydown", e => {
    const field = isText(e.target) ? e.target : null;
    if (e.ctrlKey || e.altKey || e.metaKey) return;
    const now = performance.now();
    // Inside a text field only scanner speed counts, typing must not trigger it.
    if (now - last > (field ? 100 : 500)) buffer = "";
    last = now;

    if (e.key.length === 1) {
      buffer += e.key;
      return;
    }
    if (e.key !== "Enter") return;
    const hit = buffer.match(/INV\d{4}$/i);
    buffer = "";
    if (form && hit && !(field && form.contains(field))) {
      e.preventDefault();
      form.elements.code.value = hit[0];
      form.submit();
    } else if (field && field.dataset.enter === "off") {
      // Serial number scanned into its field: keep it, do not submit yet.
      e.preventDefault();
      field.blur();
    }
  });

  // A scan into a filled field replaces its value instead of adding to it.
  document.querySelectorAll("input[data-enter=off]").forEach(i =>
    i.addEventListener("focus", () => i.select()));

  document.querySelectorAll("button[data-fill]").forEach(b =>
    b.addEventListener("click", () => {
      document.getElementById(b.dataset.fill).value = b.textContent.trim();
    }));
})();
