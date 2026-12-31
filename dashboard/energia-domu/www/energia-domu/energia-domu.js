// Dashboard strategy for Home Assistant. Entity IDs come from the local HA registry.
const DOMAIN = "tauron_amiplus";
const FULL = { columns: 12, rows: "auto" };
const info = { action: "more-info" };
const directions = [
  ["consumption", "Pobór", "transmission-tower-import", "indigo"],
  ["generation", "Oddanie", "transmission-tower-export", "teal"],
  ["balanced", "Bilans", "scale-balance", "blue-grey"],
];

function title(text, subtitle) {
  return { type: "custom:mushroom-title-card", title: text, subtitle, grid_options: FULL };
}

function section(...cards) {
  return { type: "grid", cards: cards.flat().filter(Boolean) };
}

function view(name, path, icon, sections) {
  return { type: "sections", title: name, path, icon: "mdi:" + icon,
    max_columns: 2, sections: sections.filter(s => s.cards.length) };
}

function metric(entity, label, icon, color, options = {}) {
  if (!entity) return null;
  const { columns = 6, unit = "", date = false, signed = false } = options;
  const fmt = signed ? "%+.2f" : "%.2f";
  const number = "{{ ('" + fmt + "' | format(v | float)) | replace('.', ',') }}";
  const primary = date
    ? "{% set d = as_datetime(states(entity), none) %}{{ d.strftime('%d.%m.%Y') if d else '—' }}"
    : "{% set v = states(entity) %}{% if is_number(v) %}" + number +
      (unit ? " " + unit : "") + "{% else %}—{% endif %}";
  return { type: "custom:mushroom-template-card", entity, icon: "mdi:" + icon,
    color, primary, secondary: label, multiline_secondary: true, vertical: true,
    tap_action: info, icon_tap_action: info, grid_options: { columns, rows: "auto" } };
}

function entityList(name, rows) {
  const entities = rows.filter(row => row.entity);
  return entities.length ? { type: "entities", title: name, show_header_toggle: false,
    entities, grid_options: FULL } : null;
}

function row(entity, name, icon) {
  return { entity, name, icon: "mdi:" + icon };
}

function markdown(content, entityIds) {
  return { type: "markdown", content, entity_id: entityIds.filter(Boolean), grid_options: FULL };
}

function buildViews(ids) {
  const id = key => ids.get(key);
  const q = key => JSON.stringify(id(key) || "sensor.brak_encji_tauron");
  const periodCards = suffix => directions.map(([key, name, icon, color]) =>
    metric(id(key + "_" + suffix), name + " · kWh", icon, color,
      { columns: 4, signed: key === "balanced" }));
  const periodSection = (name, suffix, sub) => {
    const cards = periodCards(suffix).filter(Boolean);
    return cards.length ? section(title(name, sub), cards) : section();
  };
  const profile = q("profile_date");
  const hours = q("reported_hours");
  const profileInfo = "{% set d = as_datetime(states(" + profile + "), none) %}" +
    "{{ d.strftime('%d.%m.%Y') if d else 'Brak daty profilu' }}" +
    "{% if has_value(" + hours + ") %} · {{ states(" + hours + ") }} godz. poboru{% endif %}";
  const bill = q("estimated_bill");
  const billInfo = "{% set d = as_datetime(state_attr(" + bill + ", 'data_through'), none) %}" +
    "{{ 'Rozliczono do ' ~ d.strftime('%d.%m.%Y') if d else 'Oczekiwanie na pełne doby' }}" +
    "{% set m = state_attr(" + bill + ", 'missing_days') %}" +
    "{% if m is number and m > 0 %} · brakujące doby: {{ m }}{% endif %}";
  const depletionLabel = "{% if state_attr(entity, 'basis') == 'measured_days' %}Dzień wyczerpania" +
    "{% else %}Przewidywane wyczerpanie{% endif %}";
  const costCards = [
    metric(id("forecast_bill"), "Prognoza na koniec miesiąca", "calendar-end", "deep-purple", {unit:"zł"}),
    metric(id("estimated_bill"), "Koszt z opłatami stałymi", "receipt-text-outline", "indigo", {unit:"zł"}),
  ].filter(Boolean);
  const creditCards = [
    metric(id("credit_balance"), "Magazyn prosumencki", "battery-high", "teal", {unit:"kWh"}),
    metric(id("credit_depletion_date"), depletionLabel, "calendar-clock", "amber", {date:true}),
  ].filter(Boolean);

  const saldoChart = id("credit_balance") && {
    type: "custom:apexcharts-card", graph_span: "7d", update_interval: "15min",
    header: { show: true, title: "Saldo magazynu · 7 dni", show_states: false },
    apex_config: { chart: { height: 200, toolbar: {show:false} },
      dataLabels: {enabled:false}, markers: {size:3}, legend: {show:false},
      yaxis: { decimalsInFloat: 1, title:{text:"kWh"} }, grid:{strokeDashArray:3} },
    series: [{ entity:id("credit_balance"), name:"Pozostało", type:"line", curve:"stepline",
      stroke_width:3, color:"#22958C", float_precision:2, unit:"kWh",
      extend_to:false, fill_raw:"null" }], grid_options:FULL,
  };

  const overview = [];
  if (costCards.length || creditCards.length) {
    overview.push(section(title("Rachunek i magazyn", billInfo), costCards, creditCards));
  }
  // Export and import can arrive on different days. Label each series separately in that case.
  const dayLabel = (key, name) => {
    const e = q(key + "_daily");
    return "{% set r = state_attr(" + e + ", 'data_range') %}" +
      "{% set s = r.split(' - ')[0] if r is string else none %}" +
      "{% set d = as_datetime(s, none) if s else none %}" +
      name + " · kWh{{ (' · ' ~ d.strftime('%d.%m')) if d else '' }}";
  };
  const daily = directions.map(([key,name,icon,color]) =>
    metric(id(key+"_daily"), dayLabel(key,name), icon,color,{columns:4,signed:key==="balanced"}));
  overview.push(section(title("Ostatni profil dobowy", profileInfo), daily, saldoChart));

  const periods = [
    section(title("Doba", profileInfo), daily),
    periodSection("Miesiąc", "monthly", "Od początku miesiąca"),
    periodSection("Rok", "yearly", "Od 1 stycznia"),
    periodSection("Ostatnie 12 miesięcy", "last_12_months", "Okres ruchomy"),
    periodSection("Od wybranej daty", "configurable", "Okres ustawiony w integracji"),
    section(entityList("Licznik i odczyt", [
      row(id("consumption_reading"),"Stan licznika poboru","counter"),
      row(id("generation_reading"),"Stan licznika oddania","counter"),
      row(id("service_status"),"Status usługi eLicznik","cloud-check-outline"),
      row(id("last_success_at"),"Ostatnie udane pobranie","clock-check-outline"),
      row(id("tariff"),"Taryfa","tag-outline"),
      row(id("profile_date"),"Data profilu dobowego","calendar-check"),
      row(id("reported_hours"),"Opublikowane godziny poboru","clock-outline"),
    ])),
  ];

  const bank = q("credit_balance");
  const credits = id("credit_balance") && markdown(
    "{% set parts = state_attr(" + bank + ", 'credits') %}" +
    "{% if not has_value(" + bank + ") or parts is none %}Oczekiwanie na rozliczenie magazynu." +
    "{% elif parts | length == 0 %}Magazyn nie ma obecnie dostępnych kWh." +
    "{% else %}| Miesiąc oddania | Pozostało | Ważne do |\n|:---|---:|---:|" +
    "{% for p in parts %}\n| {{ p.month }} | {{ ('%.3f' | format(p.kwh)) | replace('.', ',') }} kWh | " +
    "{{ as_datetime(p.expires).strftime('%d.%m.%Y') }} |{% endfor %}{% endif %}", [id("credit_balance")]);
  function attributeRows(entity, fields) {
    return fields.map(([attribute, name]) => ({type:"attribute", entity, attribute, name, suffix:" zł"}));
  }
  const forecast = q("forecast_bill");
  const scenarios = id("forecast_bill") && markdown(
    "{% if has_value(" + forecast + ") %}| Podstawa prognozy | Pełne doby w próbie | Kwota |\n" +
    "|:---|---:|---:|{% for n in [7, 28] %}{% set amount = state_attr(" + forecast +
    ", 'forecast_' ~ n ~ 'd_pln') %}{% if amount is number %}\n| Ostatnie {{ n }} dni | " +
    "{{ state_attr(" + forecast + ", 'sample_' ~ n ~ 'd_days') }} | " +
    "{{ ('%.2f' | format(amount)) | replace('.', ',') }} zł |{% endif %}{% endfor %}" +
    "{% else %}Prognoza czeka na dane pomiarowe.{% endif %}", [id("forecast_bill")]);
  const settlement = (costCards.length || creditCards.length) ? [
    section(title("Rozliczenie miesiąca", billInfo), entityList("Energia po bilansowaniu godzinowym", [
      row(id("billing_import"),"Pobór rozliczeniowy","transmission-tower-import"),
      row(id("billing_export"),"Oddanie rozliczeniowe","transmission-tower-export"),
      row(id("payable_energy"),"Energia do zapłaty","lightning-bolt-outline")]),
      title("Magazyn i opust", "Saldo według miesiąca oddania"),
      creditCards, credits),
    section(title("Koszt i prognoza", "Pełne opłaty stałe oraz energia za odczytane dni"),
      costCards,
      entityList("Składniki szacowanego rachunku", attributeRows(id("estimated_bill"), [
        ["sales_pln","Sprzedaż brutto"],["distribution_pln","Dystrybucja brutto"],
        ["net_pln","Razem netto"],["vat_pln","VAT"]])),
      title("Warianty prognozy", "Kwota główna korzysta z krótszej średniej"), scenarios),
  ] : [section(markdown("Rozliczenie jest dostępne po włączeniu szacowania faktur w opcjach licznika.", []))];
  if (id("service_status")) {
    const status = q("service_status");
    const stamp = q("last_success_at");
    for (const list of [overview, periods, settlement]) {
      const banner = markdown(
        "**{{ state_translated(" + status + ") }}**" +
        "{% set d = as_datetime(states(" + stamp + "), none) %}" +
        "{% if state_attr(" + status + ", 'using_cache') %} · Wyświetlane dane są archiwalne.{% endif %}" +
        "{% if d %} Ostatnie pobranie {{ as_local(d).strftime('%d.%m.%Y %H:%M') }}.{% endif %}",
        [id("service_status"), id("last_success_at")].filter(Boolean));
      list[0].cards.unshift({type:"conditional", conditions:[{condition:"state",entity:id("service_status"),state_not:"online"}], card:banner,grid_options:FULL});
    }
  }
  return [view("Przegląd","przeglad","home-lightning-bolt-outline",overview),
    view("Energia","energia","transmission-tower",periods),
    view("Rozliczenie","rozliczenie","receipt-text-outline",settlement)];
}

class EnergiaDomuStrategy extends HTMLElement {
  static registryDependencies = ["entities","devices"];
  static getCreateSuggestions() { return {title:"Energia domu",icon:"mdi:home-lightning-bolt-outline"}; }
  static async generate(config, hass) {
    const rows = Object.values(hass.entities || {}).filter(e =>
      e.platform === DOMAIN && e.entity_id.startsWith("sensor.") && e.device_id && e.translation_key);
    const devices = [...new Set(rows.map(e => e.device_id))];
    let device = config.device_id;
    if (!device && devices.length === 1) device = devices[0];
    if (!devices.includes(device)) {
      const message = devices.length ? "W konfiguracji strategii ustaw pole `device_id` na identyfikator licznika:\n\n" +
        devices.map(d => "- " + (hass.devices?.[d]?.name_by_user || hass.devices?.[d]?.name || "Licznik") +
          " · `" + d + "`").join("\n") :
        "Nie znaleziono encji Tauron AMIplus. Sprawdź, czy integracja jest wczytana, i odśwież pulpit.";
      return {views:[view("Przegląd","przeglad","home-outline",[section(markdown(message,[]))])]};
    }
    const ids = new Map(rows.filter(e=>e.device_id===device).map(e=>[e.translation_key,e.entity_id]));
    return {title:"Energia domu",views:buildViews(ids)};
  }
}
if (!customElements.get("ll-strategy-dashboard-energia-domu")) {
  customElements.define("ll-strategy-dashboard-energia-domu", EnergiaDomuStrategy);
}
window.customStrategies ??= [];
if (!window.customStrategies.some(s => s.type === "energia-domu" && s.strategyType === "dashboard")) {
  window.customStrategies.push({type:"energia-domu",strategyType:"dashboard",name:"Energia domu",
    description:"Tauron AMIplus · energia, magazyn i rachunek"});
}
