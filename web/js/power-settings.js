(() => {
  const addressForm = document.querySelector("#power-address");
  const groupForm = document.querySelector("#power-group-form");
  const address = document.querySelector("#power-street-query");
  const street = document.querySelector("#power-street");
  const house = document.querySelector("#power-house");
  const group = document.querySelector("#power-group");
  const status = document.querySelector("#power-settings-status");
  const saved = document.querySelector("#power-saved");
  const disable = document.querySelector("#power-disable");
  const result = document.querySelector("#power-result");
  const saveResult = document.querySelector("#power-save-result");
  let requestNumber = 0;
  let houseNumber = "";
  let resultGroup = "";
  let saving = false;
  let addressTimeout = 12000;

  const streetTypes = [
    /^(?:вулиця|вул\.?)\s+/iu,
    /^(?:проспект|просп\.?|пр-т)\s+/iu,
    /^(?:бульвар|бул\.?|б-р)\s+/iu,
    /^(?:провулок|пров\.?)\s+/iu,
    /^(?:площа|пл\.?)\s+/iu
  ];

  async function request(path = "", options) {
    const timeout = path ? addressTimeout : 12000;
    const response = await fetch("/api/power" + path, { signal: AbortSignal.timeout(timeout), ...options });
    if (!response.ok) throw new Error();
    return response.json();
  }

  function options(select, rows, label) {
    select.replaceChildren(new Option(label, ""), ...rows.map(({ id, value }) => new Option(value, String(id))));
  }

  async function lookup(path, onResult) {
    const number = ++requestNumber;
    status.textContent = "Пошук…";
    try {
      const data = await request(path);
      if (number === requestNumber) onResult(data);
    } catch {
      if (number === requestNumber) status.textContent = "Пошук YASNO тимчасово недоступний";
    }
  }

  function resetResult() {
    result.hidden = true;
    resultGroup = "";
  }

  address.addEventListener("input", () => {
    requestNumber++;
    street.parentElement.hidden = true;
    house.parentElement.hidden = true;
    resetResult();
    status.textContent = "";
  });

  addressForm.addEventListener("submit", event => {
    event.preventDefault();
    const parts = address.value.trim().match(/^(.+?)(?:\s*,\s*|\s+)(?:буд(?:инок)?\.?\s*)?([0-9]+(?:[/-][0-9]+)*(?:-?[а-яіїєґa-z])?)$/iu);
    if (!parts) {
      status.textContent = "Введи назву вулиці й номер будинку";
      return;
    }
    const [, name, number] = parts;
    const type = streetTypes.find(pattern => pattern.test(name));
    const query = (type ? name.replace(type, "") : name).trim();
    if (query.length < 3) {
      status.textContent = "Введи щонайменше три символи назви";
      return;
    }
    houseNumber = number;
    street.parentElement.hidden = true;
    house.parentElement.hidden = true;
    resetResult();
    lookup("/streets?" + new URLSearchParams({ query }), rows => {
      if (!rows.length) {
        status.textContent = "Вулицю не знайдено";
        return;
      }
      const matching = type ? rows.filter(({ value }) => type.test(value)) : rows;
      const choices = matching.length ? matching : rows;
      options(street, choices, "Вибери вулицю");
      if (matching.length === 1) {
        street.value = String(matching[0].id);
        findHouses();
      } else {
        street.parentElement.hidden = false;
        status.textContent = "";
      }
    });
  });

  street.addEventListener("change", () => {
    requestNumber++;
    house.parentElement.hidden = true;
    resetResult();
    status.textContent = "";
    if (street.value) findHouses();
  });

  const houseKey = value => value.toLocaleUpperCase("uk-UA").replace(/\s/g, "").replace(/-([А-ЯІЇЄҐA-Z])$/u, "$1");

  function findHouses() {
    lookup("/houses?" + new URLSearchParams({ streetId: street.value, query: houseNumber }), rows => {
      if (!rows.length) {
        status.textContent = "Будинок не знайдено";
        return;
      }
      options(house, rows, "Вибери будинок");
      const exact = rows.filter(({ value }) => houseKey(value) === houseKey(houseNumber));
      if (exact.length === 1) {
        house.value = String(exact[0].id);
        findGroup();
      } else {
        house.parentElement.hidden = false;
        status.textContent = "";
      }
    });
  }

  function findGroup() {
    const addressLabel = `${street.selectedOptions[0].textContent}, ${house.selectedOptions[0].textContent}`;
    lookup("/group?" + new URLSearchParams({ streetId: street.value, houseId: house.value }), data => {
      if (!data.group) {
        status.textContent = "Для цієї адреси чергу не знайдено";
        return;
      }
      resultGroup = data.group;
      document.querySelector("#power-result-address").textContent = addressLabel;
      document.querySelector("#power-result-group").textContent = `Черга YASNO ${resultGroup}`;
      result.hidden = false;
      status.textContent = "";
    });
  }

  house.addEventListener("change", () => {
    requestNumber++;
    resetResult();
    status.textContent = "";
    if (house.value) findGroup();
  });

  function showSaved(value) {
    saved.hidden = !value;
    document.querySelector("#power-saved-label").textContent = value ? `На дисплеї: черга ${value}` : "";
  }

  async function save(value) {
    if (saving) return;
    saving = true;
    const submit = groupForm.querySelector('[type="submit"]');
    requestNumber++;
    submit.disabled = disable.disabled = saveResult.disabled = true;
    try {
      await request("", {
        method: "PUT", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ group: value })
      });
      group.value = value;
      showSaved(value);
      if (value === resultGroup) resetResult();
      status.textContent = value ? `Збережено чергу ${value}` : "Показ графіка вимкнено";
    } catch {
      status.textContent = "Не вдалося зберегти налаштування";
    } finally {
      saving = false;
      submit.disabled = disable.disabled = saveResult.disabled = false;
    }
  }

  groupForm.addEventListener("submit", event => {
    event.preventDefault();
    const value = group.value.trim().replace(",", ".");
    if (!/^[1-9][0-9]{0,2}\.[1-9][0-9]?$/.test(value)) {
      status.textContent = "Введи номер черги, наприклад 23.1";
      return;
    }
    save(value);
  });
  saveResult.addEventListener("click", () => {
    if (resultGroup) save(resultGroup);
  });
  disable.addEventListener("click", () => save(""));
  request().then(data => {
    if (Number.isFinite(data.addressTimeoutSeconds) && data.addressTimeoutSeconds > 0) {
      addressTimeout = Math.ceil(Math.min((data.addressTimeoutSeconds + 4) * 1000, 2147483647));
    }
    if (!requestNumber) {
      showSaved(data.group);
      if (!group.value) group.value = data.group;
    }
  }).catch(() => {});
})();
