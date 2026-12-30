const CARD_TAG = "schedule-4heatlite-card";
const DAY_KEYS = ["sun", "mon", "tue", "wed", "thu", "fri", "sat"];
const HOUR_MS = 3600000;
const MAX_HOURS = 48;
const COLORS = { off: "#2e86de", eco: "#27ae60", normal: "#f1c40f", warm: "#e67e22", on: "#c0392b" };
const THERMOSTATS = ["local", "remote1", "remote2"];
const DEFAULT_LABELS = {
  label_format_past_on: "{start} - {end}\\n{initial} > {final}",
  label_format_future_on: "{start} - {end}\\n^{target}",
  label_format_past_off: "{start} - {end}\\n{initial} > {final}",
  label_format_future_off: "{start} - {end}",
};

const toMinutes = (hhmm) => {
  const [h, m] = hhmm.split(":").map(Number);
  return h * 60 + m;
};

const fmt = (v) => (v === null || v === undefined ? "" : `${Math.round(v * 10) / 10}`);

class FourHeatLiteScheduleCard extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._payload = null;
    this._loadedFor = null;
    this._timer = null;
  }

  setConfig(config) {
    this._config = config || {};
    this._loadedFor = null;
  }

  set hass(hass) {
    this._hass = hass;
    const state = this._config && this._config.entity ? hass.states[this._config.entity] : undefined;
    if (state && state.state !== this._loadedFor) {
      this._loadedFor = state.state;
      this._load();
    }
    this._render();
  }

  connectedCallback() {
    this._timer = setInterval(() => this._load(), 60000);
    this._resizeObserver = new ResizeObserver(() => this._render());
    this._resizeObserver.observe(this);
  }

  disconnectedCallback() {
    clearInterval(this._timer);
    this._resizeObserver.disconnect();
  }

  getCardSize() {
    return 3;
  }

  // Window and label options from the card config, clamped to valid values.
  _opts() {
    const c = this._config || {};
    const hours = (v, fallback) => {
      const n = Number(v);
      return Number.isFinite(n) ? Math.min(MAX_HOURS, Math.max(0, Math.round(n))) : fallback;
    };
    let past = hours(c.hours_past, 12);
    let future = hours(c.hours_future, 12);
    if (past + future === 0) {
      past = 12;
      future = 12;
    }
    return {
      thermostat: c.thermostat || "local",
      past,
      future,
      labelPastOn: c.label_format_past_on || c.label_format_past || c.label_format || DEFAULT_LABELS.label_format_past_on,
      labelFutureOn: c.label_format_future_on || c.label_format_future || c.label_format || DEFAULT_LABELS.label_format_future_on,
      labelPastOff: c.label_format_past_off || c.label_format_off || DEFAULT_LABELS.label_format_past_off,
      labelFutureOff: c.label_format_future_off || c.label_format_off || DEFAULT_LABELS.label_format_future_off,
    };
  }

  async _load() {
    if (!this._hass || !this._config || !this._config.entity) {
      this._payload = null;
      this._render();
      return;
    }
    const o = this._opts();
    const now = Date.now();
    try {
      this._payload = await this._hass.callWS({
        type: "4heatlite/schedule",
        entity_id: this._config.entity,
        sensor: o.thermostat,
        start: now - o.past * HOUR_MS,
        end: now + o.future * HOUR_MS,
      });
    } catch (err) {
      this._payload = { error: err.message || String(err) };
    }
    this._render();
  }

  // Readings inside a band: initial, final, avg.
  _stats(seg) {
    const values = (this._payload.readings || [])
      .filter(([t]) => t >= seg.start && t < seg.end)
      .map(([, v]) => v);
    if (values.length === 0) return { initial: null, final: null, avg: null };
    return {
      initial: values[0],
      final: values[values.length - 1],
      avg: values.reduce((a, b) => a + b, 0) / values.length,
    };
  }

  // Coverage of the window [now - past, now + future] as segments, with gaps filled as off.
  _segments(now, o) {
    const winStart = now.getTime() - o.past * HOUR_MS;
    const winEnd = now.getTime() + o.future * HOUR_MS;
    const found = [];
    const minDay = -Math.ceil(o.past / 24) - 1;
    const maxDay = Math.ceil(o.future / 24) + 1;
    for (let d = minDay; d <= maxDay; d++) {
      const dayStart = new Date(now.getFullYear(), now.getMonth(), now.getDate() + d);
      const key = DAY_KEYS[dayStart.getDay()];
      for (const seg of this._payload.days[key] || []) {
        const from = toMinutes(seg.from);
        let to = toMinutes(seg.to);
        if (to === 0) to = 24 * 60;
        const start = dayStart.getTime() + from * 60000;
        const end = dayStart.getTime() + to * 60000;
        const s = Math.max(start, winStart);
        const e = Math.min(end, winEnd);
        if (e > s) found.push({ start: s, end: e, state: seg.state });
      }
    }
    found.sort((a, b) => a.start - b.start);
    const out = [];
    let cursor = winStart;
    for (const seg of found) {
      if (seg.start > cursor) out.push({ start: cursor, end: seg.start, state: "off" });
      out.push(seg);
      cursor = Math.max(cursor, seg.end);
    }
    if (cursor < winEnd) out.push({ start: cursor, end: winEnd, state: "off" });
    for (const seg of out) {
      seg.stats = this._stats(seg);
    }
    return { segments: out, winStart, winEnd };
  }

  _values(seg) {
    const target = (this._payload.temperatures || {})[seg.state];
    return {
      initial: fmt(seg.stats.initial),
      avg: fmt(seg.stats.avg),
      final: fmt(seg.stats.final),
      target: target === undefined ? "" : fmt(target),
    };
  }

  // Label lines of a band: the past or future format with placeholders filled, split at "\n".
  _lines(seg, nowMs) {
    const labels = this._payload.labels || {};
    const o = this._opts();
    const fill = (format, values) =>
      format.replace(/\{(initial|avg|final|target|start|end)\}/g, (_, key) => values[key] ?? "");
    const times = { start: this._clock(seg.start), end: this._clock(seg.end) };
    const past = seg.start < nowMs;
    if (seg.state === "off") {
      const format = past ? o.labelPastOff : o.labelFutureOff;
      if (!format) return [labels.off || "off"];
      return fill(format, { ...this._values(seg), ...times }).split(/\\n|\n/);
    }
    if (this._payload.protocol === "ccs") return [labels[seg.state] || seg.state];
    const values = { ...this._values(seg), ...times };
    if (values.target === "") return [seg.state];
    const format = past ? o.labelPastOn : o.labelFutureOn;
    return fill(format, values).split(/\\n|\n/);
  }

  _clock(ms) {
    return new Date(ms).toTimeString().slice(0, 5);
  }

  _render() {
    const root = this.shadowRoot;
    const name = this._config ? this._config.title || "" : "";
    if (!this._payload) {
      root.innerHTML = `<ha-card><div class="pad">${name}</div></ha-card>`;
      return;
    }
    if (this._payload.error) {
      root.innerHTML = `<ha-card><div class="pad">${this._payload.error}</div></ha-card>`;
      return;
    }
    const o = this._opts();
    const labels = this._payload.labels || {};
    const now = new Date();
    const { segments, winStart, winEnd } = this._segments(now, o);
    const span = winEnd - winStart;
    const pct = (t) => ((t - winStart) / span) * 100;

    const spanMs = winEnd - winStart;
    const bandLines = segments.map((seg) =>
      ((seg.end - seg.start) / spanMs) * 100 <= 9 ? null : this._lines(seg, now.getTime())
    );
    const maxLines = Math.max(1, ...bandLines.map((l) => (l ? l.length : 1)));
    const barHeight = Math.max(34, 10 + maxLines * 13);

    const bars = segments
      .map((seg, i) => {
        const left = pct(seg.start);
        const w = pct(seg.end) - left;
        const title = this._lines(seg, now.getTime()).join(" ");
        const lines = bandLines[i] || [];
        const body = lines.map((l) => `<div>${l}</div>`).join("");
        return `<div class="seg" title="${title}" style="left:${left}%;width:${w}%;background:${COLORS[seg.state] || COLORS.off}">${body}</div>`;
      })
      .join("");

    const pxPerHour = ((this.clientWidth || 300) - 32) / (o.past + o.future);
    const tickStep = [1, 2, 3, 4, 6, 12].find((s) => s * pxPerHour >= 40) || 12;
    const ticks = [];
    for (let h = -o.past - 1; h <= o.future + 1; h++) {
      const t = new Date(now.getFullYear(), now.getMonth(), now.getDate(), now.getHours() + h);
      if (t.getHours() % tickStep !== 0 || t.getMinutes() !== 0) continue;
      const p = pct(t.getTime());
      if (p < 0 || p > 100) continue;
      ticks.push(`<div class="tick" style="left:${p}%">${String(t.getHours()).padStart(2, "0")}:00</div>`);
    }

    const header = this._payload.protocol
      ? `${this._payload.name} <span class="proto">${this._payload.protocol.toUpperCase()}</span>`
      : (labels.no_schedule || "No schedule");

    root.innerHTML = `
      <style>
        ha-card { padding: 12px 16px; }
        .title { font-weight: 500; margin-bottom: 8px; }
        .proto { font-size: 0.8em; opacity: 0.7; margin-left: 6px; }
        .bar { position: relative; height: ${barHeight}px; background: ${COLORS.off}; border-radius: 6px; overflow: hidden; }
        .seg { position: absolute; top: 0; bottom: 0; display: flex; flex-direction: column; justify-content: center; color: #fff; text-shadow: 0 0 2px rgba(0,0,0,0.7); font-size: 0.75em; line-height: 13px; text-align: center; white-space: nowrap; overflow: hidden; }
        .now { position: absolute; left: ${pct(now.getTime())}%; top: -4px; bottom: -4px; width: 2px; background: var(--primary-text-color, #fff); }
        .ticks { position: relative; height: 18px; margin-top: 4px; font-size: 0.7em; opacity: 0.8; }
        .tick { position: absolute; transform: translateX(-50%); white-space: nowrap; }
      </style>
      <ha-card>
        <div class="pad">
          <div class="title">${header}</div>
          <div class="bar">${bars}<div class="now"></div></div>
          <div class="ticks">${ticks.join("")}</div>
        </div>
      </ha-card>`;
  }
}

class HeatliteScheduleCardEditor extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._config = {};
    this._thermostats = null;
    this._thermostatsFor = null;
    this._labels = null;
  }

  setConfig(config) {
    this._config = { thermostat: "local", hours_past: 12, hours_future: 12, ...DEFAULT_LABELS, ...(config || {}) };
    this._render();
  }

  set hass(hass) {
    this._hass = hass;
    this._loadLabels();
    this._loadThermostats();
    this._render();
  }

  async _loadLabels() {
    if (this._labels || !this._hass) return;
    try {
      this._labels = await this._hass.callWS({ type: "4heatlite/card_labels" });
    } catch (err) {
      this._labels = {};
    }
    this._render();
  }

  _t(key) {
    return (this._labels && this._labels[key]) || key;
  }

  async _loadThermostats() {
    const entity = this._config.entity;
    if (!entity || !this._hass || this._thermostatsFor === entity) return;
    this._thermostatsFor = entity;
    const now = Date.now();
    try {
      const res = await this._hass.callWS({
        type: "4heatlite/schedule",
        entity_id: entity,
        start: now,
        end: now + 1000,
      });
      this._thermostats = res.thermostats || ["local"];
    } catch (err) {
      this._thermostats = ["local"];
    }
    this._render();
  }

  _schema() {
    const thermostats = this._thermostats || ["local"];
    return [
      {
        name: "entity",
        required: true,
        selector: { entity: { domain: "select", integration: "4heatlite" } },
      },
      { name: "title", selector: { text: {} } },
      {
        name: "thermostat",
        selector: {
          select: {
            mode: "dropdown",
            options: thermostats.map((t) => ({ value: t, label: this._t(`thermostat_${t}`) })),
          },
        },
      },
      { name: "hours_past", selector: { number: { min: 0, max: MAX_HOURS, mode: "box", unit_of_measurement: "h" } } },
      { name: "hours_future", selector: { number: { min: 0, max: MAX_HOURS, mode: "box", unit_of_measurement: "h" } } },
      { name: "label_format_past_on", selector: { text: {} } },
      { name: "label_format_future_on", selector: { text: {} } },
      { name: "label_format_past_off", selector: { text: {} } },
      { name: "label_format_future_off", selector: { text: {} } },
    ];
  }

  _render() {
    if (!this.shadowRoot || !this._hass) return;
    if (!this.shadowRoot.querySelector("ha-form")) {
      this.shadowRoot.innerHTML = `<style>.legend { font-size: 0.85em; opacity: 0.8; margin: 8px 0; white-space: pre-line; }</style><ha-form id="main"></ha-form><div class="legend"></div><ha-form id="labels"></ha-form>`;
      for (const form of this.shadowRoot.querySelectorAll("ha-form")) {
        form.addEventListener("value-changed", (ev) => {
          ev.stopPropagation();
          const value = ev.detail.value || {};
          this._config = { ...this._config, ...value };
          if (!this._config.title) delete this._config.title;
          this.dispatchEvent(new CustomEvent("config-changed", {
            detail: { config: { type: `custom:${CARD_TAG}`, ...this._config } },
            bubbles: true,
            composed: true,
          }));
        });
        form.computeLabel = (schema) => this._t(`editor_${schema.name}`);
      }
    }
    const schema = this._schema();
    const isLabel = (s) => s.name.startsWith("label_format");
    const main = this.shadowRoot.querySelector("#main");
    const labels = this.shadowRoot.querySelector("#labels");
    main.hass = labels.hass = this._hass;
    main.data = labels.data = this._config;
    main.schema = schema.filter((s) => !isLabel(s));
    labels.schema = schema.filter(isLabel);
    this.shadowRoot.querySelector(".legend").textContent = this._t("editor_legend");
  }
}

customElements.define(`${CARD_TAG}-editor`, HeatliteScheduleCardEditor);

FourHeatLiteScheduleCard.getConfigElement = () => document.createElement(`${CARD_TAG}-editor`);
FourHeatLiteScheduleCard.getStubConfig = (hass) => {
  const entity = Object.keys(hass.states).find((id) => id.startsWith("select.") && id.endsWith("_schedule"));
  return {
    entity: entity || "",
    thermostat: "local",
    hours_past: 12,
    hours_future: 12,
    ...DEFAULT_LABELS,
  };
};

customElements.define(CARD_TAG, FourHeatLiteScheduleCard);
window.customCards = window.customCards || [];
window.customCards.push({
  type: CARD_TAG,
  name: "4HEAT Lite Schedule",
  description: "Timeline of the stove schedule, centered on now",
  preview: true,
});
