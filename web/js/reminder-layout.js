(() => {
  const panel = document.querySelector("#reminders-controls");
  const display = document.querySelector(".display");
  const fields = [
    ["reminders-width", "Ширина", 23, 36, 0.5, 27.5, "%"],
    ["reminders-heading-size", "Заголовок", 12, 26, 1, 19, "px"],
    ["reminders-text-size", "Текст", 10, 24, 1, 14, "px"]
  ];
  const endpoint = "/api/reminder-layout";
  const switches = [
    ["battery-enabled", "Підключити зчитування батареї"],
    ["battery-visible", "Показувати батарею на дисплеї"],
    ["dark-theme", "Чорна тема дисплея"],
    ["auto-theme", "Автоматична тема (07:00–18:00)"],
    ["picture-enabled", "Показувати картинку на дисплеї"],
    ["power-grid-visible", "Показувати шахматку світла"]
  ];
  const switchValues = {};
  let pending = {};
  let sending = false;
  let revision = 0;
  let timer;
  let pictureRevision;
  let requestedPicture;
  const picturePanel = document.querySelector("#display-picture");

  // All values in this markup come from the static field definitions above.
  panel.innerHTML = fields.map(([id, label, min, max, step, value]) => `
    <label>${label} <output for="${id}"></output>
      <input type="range" id="${id}" min="${min}" max="${max}" step="${step}" value="${value}">
    </label>
  `).join("") + switches.map(([id, label]) => `
    <label class="layout-switch"><input type="checkbox" id="${id}"> ${label}</label>
  `).join("") + '<button type="button">Скинути розміри</button><span class="layout-status" role="status"></span>';
  const status = panel.querySelector(".layout-status");
  const manualTheme = panel.querySelector("#dark-theme");
  const kyivHour = new Intl.DateTimeFormat("en-GB", { timeZone: "Europe/Kyiv", hour: "numeric", hourCycle: "h23" });

  function updateTheme() {
    if (!display) return;
    let dark = Boolean(switchValues["dark-theme"]);
    if (switchValues["auto-theme"]) {
      const hour = Number(kyivHour.format(new Date()));
      dark = hour < 7 || hour >= 18;
    }
    display.classList.toggle("dark-theme", dark);
  }

  function updatePicture() {
    if (!picturePanel) return;
    const revision = switchValues["picture-enabled"] ? pictureRevision : null;
    if (revision === requestedPicture) return;
    requestedPicture = revision;
    if (!revision) {
      display.classList.remove("with-picture");
      picturePanel.hidden = true;
      picturePanel.replaceChildren();
      return;
    }
    const picture = new Image();
    picture.alt = "Зображення для дисплея";
    picture.onload = () => {
      if (requestedPicture !== revision) return;
      picturePanel.replaceChildren(picture);
      picturePanel.hidden = false;
      display.classList.add("with-picture");
    };
    picture.onerror = () => {
      if (requestedPicture !== revision) return;
      display.classList.remove("with-picture");
      picturePanel.hidden = true;
      picturePanel.replaceChildren();
    };
    picture.src = "/api/display-picture?v=" + encodeURIComponent(revision);
  }

  function apply(layout) {
    for (const [id, , , , , , unit] of fields) {
      if (!Number.isFinite(layout[id])) continue;
      const input = panel.querySelector("#" + id);
      input.value = layout[id];
      input.previousElementSibling.value = input.value + unit;
      display?.style.setProperty("--" + id, input.value + unit);
    }
    for (const [id] of switches) {
      if (typeof layout[id] !== "boolean") continue;
      switchValues[id] = layout[id];
      panel.querySelector("#" + id).checked = layout[id];
    }
    manualTheme.disabled = Boolean(switchValues["auto-theme"]);
    updateTheme();
    if ("pictureRevision" in layout) pictureRevision = layout.pictureRevision;
    updatePicture();
    if (display) {
      display.classList.toggle("power-grid-enabled", Boolean(switchValues["power-grid-visible"]));
      const visible = Boolean(switchValues["battery-enabled"] && switchValues["battery-visible"]);
      const changed = display.classList.contains("with-battery") !== visible;
      display.classList.toggle("with-battery", visible);
      document.querySelector("#battery-strip").hidden = !visible;
      if (changed) display.dispatchEvent(new Event("battery-visibility"));
    }
  }

  async function sync() {
    const startedAt = revision;
    try {
      const response = await fetch(endpoint, { signal: AbortSignal.timeout(4000) });
      if (!response.ok) throw new Error();
      const layout = await response.json();
      if (startedAt === revision && !sending && !Object.keys(pending).length) {
        apply(layout);
        status.textContent = "";
      }
    } catch {
      if (!sending) status.textContent = "Немає зв’язку із сервером";
    } finally {
      window.setTimeout(sync, 1000);
    }
  }

  async function save() {
    if (sending || !Object.keys(pending).length) return;
    sending = true;
    const updates = pending;
    pending = {};
    let retry = false;
    try {
      const response = await fetch(endpoint, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(updates),
        signal: AbortSignal.timeout(4000)
      });
      if (!response.ok) throw new Error();
      apply({ ...await response.json(), ...Object.fromEntries(
        Object.entries(pending).filter(([, value]) => typeof value === "number")
      ) });
      status.textContent = "";
    } catch {
      pending = { ...updates, ...pending };
      retry = true;
      status.textContent = "Зміни ще не збережено";
    } finally {
      revision++;
      sending = false;
      if (Object.keys(pending).length) {
        clearTimeout(timer);
        timer = window.setTimeout(save, retry ? 1500 : 150);
      }
    }
  }

  function change(updates) {
    revision++;
    Object.assign(pending, updates);
    apply(Object.fromEntries(Object.entries(updates).filter(([, value]) => typeof value === "number")));
    clearTimeout(timer);
    timer = window.setTimeout(save, 150);
  }

  const defaults = Object.fromEntries(fields.map(([id, , , , , value]) => [id, value]));
  apply(defaults);
  for (const [id] of fields) {
    const input = panel.querySelector("#" + id);
    input.addEventListener("input", () => change({ [id]: input.valueAsNumber }));
  }
  for (const [id] of switches) {
    const input = panel.querySelector("#" + id);
    input.addEventListener("change", () => change({ [id]: input.checked }));
  }
  panel.querySelector("button").addEventListener("click", () => change(defaults));
  const settings = document.querySelector(".reminders-settings");
  settings?.addEventListener("toggle", () => { panel.hidden = !settings.open; });
  if (display) window.setInterval(updateTheme, 1000);
  sync();
})();
