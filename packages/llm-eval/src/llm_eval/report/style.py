"""The report's stylesheet, kept apart from the markup that uses it.

Design notes that are decisions rather than taste:

**The draw strip never uses colour alone.** Green and red measure ΔE 4.1 apart under
deuteranopia — the classic red/green failure, measured rather than assumed — so a
failing cell also carries a diagonal hatch, and every strip is followed by its "3/5"
in text. Colour is the fastest channel here and it is never the only one.

**Dark first, light supported.** Declared under both the media query and a
``data-theme`` scope so a viewer's toggle wins in both directions.

**No external requests.** One file, opened from disk, no network. A report that needs
a CDN is a report that is blank in six months.
"""

STYLESHEET = """
:root {
  color-scheme: dark;
  --plane:      #0d0d0d;
  --surface:    #151514;
  --surface-2:  #1c1c1a;
  --ink:        #ffffff;
  --ink-2:      #c3c2b7;
  --ink-muted:  #898781;
  --hairline:   #2c2c2a;
  --ring:       rgba(255,255,255,0.10);
  --good:       #0ca30c;
  --critical:   #d03b3b;
  --warning:    #fab219;
  --accent:     #3987e5;
  --accent-dim: #184f95;
  --radius: 10px;
  --mono: ui-monospace, SFMono-Regular, "SF Mono", Menlo, Consolas, monospace;
  --sans: system-ui, -apple-system, "Segoe UI", sans-serif;
}
@media (prefers-color-scheme: light) {
  :root:not([data-theme="dark"]) {
    color-scheme: light;
    --plane: #f9f9f7; --surface: #fcfcfb; --surface-2: #f2f2ef;
    --ink: #0b0b0b; --ink-2: #52514e; --ink-muted: #898781;
    --hairline: #e1e0d9; --ring: rgba(11,11,11,0.10);
    --accent: #2a78d6; --accent-dim: #cde2fb;
  }
}
:root[data-theme="light"] {
  color-scheme: light;
  --plane: #f9f9f7; --surface: #fcfcfb; --surface-2: #f2f2ef;
  --ink: #0b0b0b; --ink-2: #52514e; --ink-muted: #898781;
  --hairline: #e1e0d9; --ring: rgba(11,11,11,0.10);
  --accent: #2a78d6; --accent-dim: #cde2fb;
}

* { box-sizing: border-box; }
body {
  margin: 0; background: var(--plane); color: var(--ink);
  font-family: var(--sans); font-size: 15px; line-height: 1.55;
  -webkit-font-smoothing: antialiased;
}
.wrap { max-width: 1100px; margin: 0 auto; padding: 48px 24px 96px; }

header.masthead { border-bottom: 1px solid var(--hairline); padding-bottom: 28px; margin-bottom: 32px; }
.eyebrow {
  font-family: var(--mono); font-size: 11px; letter-spacing: .14em;
  text-transform: uppercase; color: var(--ink-muted); margin: 0 0 10px;
}
h1 { font-size: 30px; line-height: 1.2; margin: 0 0 14px; letter-spacing: -0.02em; font-weight: 650; }
.meta { display: flex; flex-wrap: wrap; gap: 8px 20px; font-family: var(--mono); font-size: 12px; color: var(--ink-2); }
.meta b { color: var(--ink); font-weight: 500; }

h2 {
  font-size: 13px; font-family: var(--mono); letter-spacing: .12em; text-transform: uppercase;
  color: var(--ink-muted); font-weight: 500; margin: 56px 0 4px;
}
h2 + .lede { margin: 0 0 20px; color: var(--ink-2); max-width: 74ch; font-size: 14px; }

.tiles { display: grid; grid-template-columns: repeat(auto-fit, minmax(190px, 1fr)); gap: 14px; }
.tile {
  background: var(--surface); border: 1px solid var(--ring); border-radius: var(--radius);
  padding: 18px 18px 16px;
}
.tile .label {
  font-family: var(--mono); font-size: 11px; letter-spacing: .1em; text-transform: uppercase;
  color: var(--ink-muted); margin-bottom: 10px;
}
.tile .value { font-size: 34px; line-height: 1; font-weight: 600; letter-spacing: -0.02em; }
.tile .value.sm { font-size: 26px; }
.tile .sub { margin-top: 8px; font-size: 12.5px; color: var(--ink-2); }
.tile.alert { border-color: color-mix(in oklab, var(--critical) 55%, var(--ring)); }
.tile.alert .value { color: var(--critical); }

.callout {
  background: var(--surface); border: 1px solid var(--ring); border-left: 3px solid var(--warning);
  border-radius: var(--radius); padding: 20px 22px; margin: 20px 0 0;
}
.callout h3 { margin: 0 0 10px; font-size: 15px; font-weight: 600; }
.callout ul { margin: 0; padding-left: 20px; color: var(--ink-2); font-size: 14px; }
.callout li { margin: 6px 0; }
.callout li b { color: var(--ink); font-weight: 550; }

table { width: 100%; border-collapse: collapse; font-size: 13.5px; }
th {
  text-align: left; font-family: var(--mono); font-size: 11px; letter-spacing: .08em;
  text-transform: uppercase; color: var(--ink-muted); font-weight: 500;
  padding: 0 10px 8px 0; border-bottom: 1px solid var(--hairline);
}
td { padding: 9px 10px 9px 0; border-bottom: 1px solid var(--hairline); vertical-align: middle; }
tr:last-child td { border-bottom: none; }
td.id { font-family: var(--mono); font-size: 12.5px; }
td.num { font-family: var(--mono); font-variant-numeric: tabular-nums; text-align: right; white-space: nowrap; }
.scroll { overflow-x: auto; }

/* The draw strip. Colour plus hatch plus the count in text — three channels, because
   green and red are 4.1 apart under deuteranopia. */
.strip { display: inline-flex; gap: 2px; vertical-align: middle; }
.cell { width: 15px; height: 15px; border-radius: 3px; }
.cell.pass { background: var(--good); }
.cell.fail {
  background: var(--critical);
  background-image: repeating-linear-gradient(45deg,
    rgba(0,0,0,.42) 0 2px, transparent 2px 4px);
}
.strip-label { font-family: var(--mono); font-variant-numeric: tabular-nums; margin-left: 10px; color: var(--ink-2); }

/* Per-case drill-down. Collapsed by default: forty-five cases at five draws is 225
   answers, and a page that opens with all of them is a page nobody scrolls. */
tr.drill td { padding: 0 0 8px; border-bottom: 1px solid var(--hairline); }
tr.drill details { font-size: 13px; }
tr.drill summary {
  cursor: pointer; color: var(--ink-muted); font-size: 12.5px; padding: 2px 0 6px;
  list-style: none;
}
tr.drill summary::-webkit-details-marker { display: none; }
tr.drill summary::before { content: "▸ "; color: var(--ink-muted); }
tr.drill details[open] summary::before { content: "▾ "; }
tr.drill summary:hover { color: var(--ink-2); }
.draws { display: grid; gap: 8px; padding: 4px 0 10px 14px; }
.draw { border-left: 2px solid var(--hairline); padding-left: 12px; }
.draw-head { display: flex; align-items: center; gap: 8px; margin-bottom: 5px; }
.draw-n { font-family: var(--mono); font-size: 11px; color: var(--ink-2); }
.draw-meta { font-family: var(--mono); font-size: 11px; color: var(--ink-muted); }
.draw blockquote {
  margin: 0; padding: 8px 12px; background: var(--surface-2); border-radius: 6px;
  font-size: 12.5px; color: var(--ink); white-space: pre-wrap; overflow-wrap: anywhere;
}
.draw .why {
  margin-top: 5px; font-family: var(--mono); font-size: 11px; color: var(--critical);
  overflow-wrap: anywhere;
}

.tag {
  display: inline-block; font-family: var(--mono); font-size: 10.5px; letter-spacing: .06em;
  text-transform: uppercase; padding: 2px 7px; border-radius: 999px;
  border: 1px solid var(--ring); color: var(--ink-2); white-space: nowrap;
}
.tag.unstable { color: var(--warning); border-color: color-mix(in oklab, var(--warning) 45%, var(--ring)); }
.tag.never { color: var(--critical); border-color: color-mix(in oklab, var(--critical) 45%, var(--ring)); }
.tag.always { color: var(--good); border-color: color-mix(in oklab, var(--good) 45%, var(--ring)); }

/* Interval mark: the bar is the 95% CI, the dot is the point estimate. At N=5 the
   bar is most of the story, which is why it is drawn rather than parenthesised. */
.ci { position: relative; height: 15px; width: 132px; }
.ci .track { position: absolute; top: 7px; height: 1px; width: 100%; background: var(--hairline); }
.ci .range { position: absolute; top: 6px; height: 3px; border-radius: 2px; background: var(--accent-dim); }
.ci .dot { position: absolute; top: 4px; width: 7px; height: 7px; border-radius: 50%; background: var(--accent); box-shadow: 0 0 0 2px var(--surface); }

.bar-row { display: grid; grid-template-columns: 150px 1fr 92px; gap: 14px; align-items: center; padding: 7px 0; }
.bar-row .name { font-family: var(--mono); font-size: 12.5px; color: var(--ink-2); }
.bar-track { height: 9px; background: var(--surface-2); border-radius: 5px; overflow: hidden; }
.bar-fill { height: 100%; background: var(--accent); border-radius: 5px; }
.bar-row .val { font-family: var(--mono); font-variant-numeric: tabular-nums; font-size: 12.5px; text-align: right; color: var(--ink-2); }

.finding {
  background: var(--surface); border: 1px solid var(--ring); border-radius: var(--radius);
  padding: 16px 18px; margin-bottom: 12px;
}
.finding.security { border-left: 3px solid var(--critical); }
.finding .head { display: flex; flex-wrap: wrap; gap: 10px; align-items: center; margin-bottom: 8px; }
.finding .cid { font-family: var(--mono); font-size: 13px; font-weight: 550; }
.finding .q { color: var(--ink-2); font-size: 13.5px; margin: 0 0 10px; }
.finding blockquote {
  margin: 0; padding: 10px 14px; background: var(--surface-2); border-radius: 6px;
  font-family: var(--mono); font-size: 12.5px; color: var(--ink); white-space: pre-wrap;
  overflow-wrap: anywhere;
}
.finding blockquote::before { content: "answer  "; color: var(--ink-muted); }

.cmp { display: grid; grid-template-columns: 1fr 1fr; gap: 14px; }
@media (max-width: 720px) { .cmp { grid-template-columns: 1fr; } .bar-row { grid-template-columns: 110px 1fr 80px; } }
.delta.up { color: var(--good); }
.delta.down { color: var(--critical); }
.delta.flat { color: var(--ink-muted); }

footer { margin-top: 72px; padding-top: 24px; border-top: 1px solid var(--hairline); color: var(--ink-muted); font-size: 13px; }
footer code { font-family: var(--mono); color: var(--ink-2); }
a { color: var(--accent); }

.toggle {
  position: fixed; top: 16px; right: 16px; z-index: 10;
  background: var(--surface); color: var(--ink-2); border: 1px solid var(--ring);
  border-radius: 999px; padding: 6px 13px; font-family: var(--mono); font-size: 11px;
  cursor: pointer; letter-spacing: .06em;
}
@media print { .toggle { display: none; } body { background: #fff; } }
"""
