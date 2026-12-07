"""Visual v3 do LeadMap (antigo Radar de Leads): login, jobs por conta e leads salvos no SQLite, conta e gráficos em SVG.

Uso (em engine/serve.py, logo depois da definição de PAGE):

    from ui_extra import patch
    PAGE = patch(PAGE)

Só acrescenta CSS, HTML e JS ao PAGE; a API de jobs e o worker continuam iguais.
Sem style="" inline (a CSP da engine bloqueia) e sem .innerHTML.
"""

import logging

logger = logging.getLogger(__name__)

_E = lambda s: s.replace("{", "{{").replace("}", "}}")  # PAGE é um template do str.format

_SVG = ('<svg width="%d" height="%d" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" '
        'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 21s7-6.2 7-11.5A7 7 0 0 0 5 9.5C5 14.8 12 21 12 21z"/>'
        '<circle cx="12" cy="9.5" r="2.5"/></svg>')
BRAND = '<span class="brand-mark" aria-hidden="true">' + _SVG % (16, 16) + '</span>'
HERO = '<span class="hero-ic" aria-hidden="true">' + _SVG % (18, 18) + '</span>'

CSS = r"""
.locked .workspace, .locked .rail { display: none; }
.defs { position: absolute; width: 0; height: 0; }
.hp { fill: var(--ink-soft); opacity: .5; }
.auth { position: fixed; inset: 0; z-index: 80; background: var(--bg); display: grid; grid-template-columns: 1.1fr 1fr; overflow: auto; }
.auth[hidden] { display: none; }
.auth-l { padding: 44px clamp(24px,5vw,72px); display: flex; flex-direction: column; justify-content: space-between; gap: 28px; }
.at { font-weight: 300; font-size: clamp(36px,4.6vw,58px); line-height: 1.05; letter-spacing: -.02em; margin: 0 0 16px; }
.ring { width: min(240px,60%); }
.auth-r { display: grid; place-items: center; padding: 24px; }
.acard { width: min(430px,100%); background: var(--surface); border: 1px solid var(--border); border-radius: 28px; padding: 30px; }
.acard h2 { font-weight: 300; font-size: 32px; margin: 0 0 4px; }
.seg2 { display: grid; grid-template-columns: 1fr 1fr; gap: 4px; padding: 5px; border: 1px solid var(--border); border-radius: 999px; margin: 18px 0 20px; }
.seg2 button { border: 0; border-radius: 999px; padding: 8px; background: none; color: var(--ink-soft); cursor: pointer; }
.seg2 button.on { background: var(--surface-2); color: var(--ink); }
.fl { display: grid; gap: 6px; font-size: 13px; color: var(--ink-soft); margin-bottom: 14px; }
.fi { width: 100%; padding: 13px 14px; background: var(--surface-2); border: 1px solid var(--border); border-radius: 16px; color: var(--ink); }
.fi:focus { outline: 0; border-color: var(--accent); }
.err { color: var(--bad); font-size: 13px; min-height: 20px; margin: 12px 0 0; }
.okm { color: var(--accent); font-size: 13px; }
.mu { color: var(--ink-soft); font-size: 13px; }
/* ---- login v2: painel com gradiente, cartão elevado e foco visível ---- */
.auth { grid-template-columns: 1.12fr 1fr; background: var(--bg); }
.auth-l { position: relative; overflow: hidden; isolation: isolate;
  background: linear-gradient(160deg, var(--surface) 0%, var(--bg) 62%); border-right: 1px solid var(--border); }
.auth-l::before { content: ""; position: absolute; z-index: -1; width: 480px; height: 480px; right: -160px; top: -140px;
  background: radial-gradient(circle, var(--accent) 0%, transparent 62%); opacity: .14; }
.auth-l::after { content: ""; position: absolute; z-index: -1; width: 380px; height: 380px; left: -140px; bottom: -140px;
  background: radial-gradient(circle, var(--accent) 0%, transparent 62%); opacity: .08; }
.auth .brand { font-size: 17px; font-weight: 700; letter-spacing: .01em; }
.at { font-size: clamp(38px,4.8vw,62px); }
.auth .mu { font-size: 14px; line-height: 1.65; max-width: 46ch; }
.afeat { list-style: none; margin: 26px 0 0; padding: 0; display: grid; gap: 12px; }
.afeat li { display: flex; gap: 12px; align-items: flex-start; font-size: 14px; }
.afeat b { display: block; font-weight: 600; }
.afeat span { color: var(--ink-soft); font-size: 13px; }
.afeat .tick { flex: none; width: 22px; height: 22px; border-radius: 50%; display: grid; place-items: center;
  background: var(--accent); color: var(--accent-ink); font-size: 13px; font-weight: 700; margin-top: 1px; }
.auth .ring { filter: drop-shadow(0 0 26px var(--accent)); opacity: .9; }
.auth-r { background: radial-gradient(600px 400px at 50% 0%, var(--surface) 0%, var(--bg) 70%); }
.auth .acard { box-shadow: 0 30px 80px rgba(0,0,0,.45); padding: 34px 32px; }
.auth .acard h2 { font-size: 30px; letter-spacing: -.01em; }
.auth .seg2 { background: var(--surface-2); }
.auth .fi { transition: border-color .15s, box-shadow .15s, transform .15s; }
.auth .fi:focus { border-color: var(--accent); box-shadow: 0 0 0 3px var(--surface-3); }
.auth .fi::placeholder { color: var(--ink-soft); opacity: .7; }
.auth .btn-primary { transition: transform .12s, filter .12s; }
.auth .btn-primary:hover { filter: brightness(1.07); }
.auth .btn-primary:active { transform: scale(.98); }
.auth .err:not(:empty) { animation: aShake .25s ease-out; }
@keyframes aShake { 25% { transform: translateX(-4px); } 75% { transform: translateX(4px); } }
.uw { position: relative; }
button.avatar { border: 0; cursor: pointer; }
.um { position: absolute; right: 0; top: 52px; z-index: 40; min-width: 230px; background: var(--surface); border: 1px solid var(--border); border-radius: 20px; padding: 16px; display: grid; gap: 2px; box-shadow: 0 20px 40px rgba(0,0,0,.35); }
.um[hidden] { display: none; }
.umb { margin-top: 8px; border: 1px solid var(--border); background: var(--surface-2); border-radius: 999px; padding: 9px; font-weight: 500; cursor: pointer; color: var(--ink); }
.umb:hover { border-color: var(--accent); }
#out:hover { border-color: var(--bad); color: var(--bad); }
.g2 { display: grid; grid-template-columns: repeat(2,minmax(0,1fr)); gap: 16px; }
.g2 h2 { margin: 0 0 16px; font-size: 19px; font-weight: 400; }
.dh { margin-top: 22px !important; }
.rowb { display: flex; gap: 10px; flex-wrap: wrap; align-items: center; margin-top: 6px; }
.btn2 { border: 1px solid var(--border); background: var(--surface-2); color: var(--ink); border-radius: 999px; padding: 11px 18px; font-weight: 600; cursor: pointer; }
.dng { border: 1px solid var(--bad); color: var(--bad); background: none; border-radius: 999px; padding: 11px 18px; font-weight: 700; cursor: pointer; }
.sws { display: flex; gap: 8px; margin: 0 0 16px; }
.sw { width: 32px; height: 32px; border-radius: 50%; border: 2px solid transparent; box-shadow: inset 0 0 0 2px var(--surface); cursor: pointer; padding: 0; }
.sw.on { border-color: var(--ink); }
.sw0 { background: #c9f53b; } .sw1 { background: #7be0b4; } .sw2 { background: #8ab4ff; } .sw3 { background: #ffb86b; } .sw4 { background: #ff8fab; } .sw5 { background: #d0a2ff; }
.pbig { display: flex; align-items: center; gap: 14px; margin-bottom: 16px; }
.pbig .avatar { width: 60px; height: 60px; font-size: 20px; }
.kv { display: flex; gap: 10px; margin-bottom: 14px; }
.kv div { flex: 1; background: var(--surface-2); border-radius: 18px; padding: 12px 16px; }
.kv b { display: block; font-size: 26px; font-weight: 300; }
.pl { display: flex; gap: 8px; margin: 12px 0; }
.pl button { border: 1px solid var(--border); background: var(--surface-2); border-radius: 999px; padding: 6px 14px; font-size: 13px; color: var(--ink-soft); cursor: pointer; }
.pl button.on { color: var(--ink); border-color: var(--ink-soft); }
.chart { width: 100%; height: auto; display: block; overflow: visible; }
.chart text { font: 11px var(--sans); fill: var(--ink-soft); }
.chart text.sel { fill: var(--ink); }
.chart .dc { cursor: pointer; }
.dsv { max-width: 230px; }
.dn1 { stroke: var(--accent); } .dn2 { stroke: var(--ink); } .dn3 { stroke: url(#h); }
.chart text.dct { font-size: 22px; font-weight: 300; fill: var(--ink); }
.bon { fill: var(--accent); } .boff { fill: url(#h); }
.ln { fill: none; stroke: var(--ink); stroke-width: 2; }
.arf { fill: var(--surface-2); opacity: .7; }
.mk, .tip { fill: var(--accent); }
.chart text.tipt { fill: var(--accent-ink); font-weight: 700; }
.vl { stroke: var(--ink-soft); stroke-dasharray: 3 3; }
.eqa { fill: var(--accent); } .eqb { fill: var(--ink-soft); opacity: .55; }
.activity-bars, .trend-line { display: block; height: auto; }
.activity-labels { display: none; }
#quality-chart { width: 55%; }
.btn-ghost, .btn-open { border-radius: 999px; }
.modal { border-radius: 28px; }
.topbar { display: flex; flex-wrap: wrap; align-items: center; gap: 12px 16px; }
.top-right { display: contents; }
.brand { order: 0; margin-right: auto; }
.header-nav { order: 1; }
.version { order: 2; margin-left: auto; }
.theme-toggle { display: none !important; }
.uw { order: 4; }
.radar-hero { display: block; margin-bottom: 6px; }
.radar-hero::before { width: 38px; height: 38px; font-size: 16px; background: var(--surface-2); border: 0; color: var(--ink); }
.radar-hero h1 { font-size: 19px; font-weight: 400; letter-spacing: 0; line-height: 1.3; }
.radar-hero p { margin: 4px 0 22px; }
.radar-hero::before { display: none; }
.hero-ic { float: right; width: 38px; height: 38px; border-radius: 50%; background: var(--surface-2); color: var(--ink); display: grid; place-items: center; }
.brand-mark svg { display: block; }
.opts { top: calc(100% + 8px); max-height: 280px; padding: 8px; background: var(--surface); border: 1px solid var(--border); border-radius: 20px; box-shadow: 0 24px 48px rgba(0,0,0,.45); scrollbar-width: thin; scrollbar-color: var(--border) transparent; }
:root[data-theme="light"] .opts { box-shadow: 0 16px 36px rgba(0,0,0,.14); }
.opts:not([hidden]) { animation: ddIn .12s ease-out; }
@keyframes ddIn { from { opacity: 0; transform: translateY(-4px); } to { opacity: 1; transform: none; } }
.opts::-webkit-scrollbar { width: 10px; }
.opts::-webkit-scrollbar-track { background: transparent; }
.opts::-webkit-scrollbar-thumb { background: var(--border); border-radius: 999px; border: 3px solid var(--surface); }
.opts li { display: flex; align-items: center; gap: 10px; padding: 10px 12px; border-radius: 12px; font-size: 14px; color: var(--ink); }
.opts li::before { content: ""; width: 6px; height: 6px; border-radius: 50%; background: var(--border); flex: none; transition: background .15s, box-shadow .15s !important; }
.opts li:hover, .opts li[aria-selected=true] { background: var(--surface-2); color: var(--ink); }
.opts li:hover::before, .opts li[aria-selected=true]::before { background: var(--accent); box-shadow: 0 0 0 3px rgba(201,245,59,.18); }
.opts li[aria-selected=true] { box-shadow: inset 0 0 0 1px var(--accent); }
.header-nav { border-radius: 999px; padding: 5px; }
.header-nav .seg-btn { border-radius: 999px; }
#btn-back { display: none !important; }
.header-nav { position: relative; }
.header-nav .seg-btn { position: relative; z-index: 1; transition: color .25s !important; }
.header-nav .seg-btn.active { background: transparent !important; box-shadow: none !important; color: var(--ink); }
.nav-pill { position: absolute; left: 0; top: 5px; bottom: 5px; width: 0; border-radius: 999px; background: var(--surface-2); box-shadow: inset 0 0 0 1px var(--border); transition: transform .35s cubic-bezier(.4,0,.2,1), width .35s cubic-bezier(.4,0,.2,1), opacity .2s !important; pointer-events: none; }
@keyframes viewIn { from { opacity: 0; transform: translateY(10px); } to { opacity: 1; transform: none; } }
#view-radar:not([hidden]), #view-site:not([hidden]), #view-conta:not([hidden]) { animation: viewIn .3s ease-out both; }
.gone, .goal-track, .goal-meta-row { display: none !important; }
.saved { grid-column: 1/-1; width: 100%; margin: 8px 0 24px; }
.saved-bar { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 12px; margin-bottom: 14px; }
.saved-bar h2 { font-size: 19px; font-weight: 400; margin: 0; }
.saved-tools { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
.saved .semp { display: flex; gap: 12px; align-items: center; }
.saved .semp img { width: 50px; height: 50px; border-radius: 12px; object-fit: cover; flex: none; }
.saved .semp b { display: block; }
.saved .semp small { display: block; color: var(--ink-soft); font-size: 12px; }
.saved a { color: var(--accent); text-decoration: none; margin-right: 8px; }
.saved .c-acao a.ver { margin: 0; background: var(--accent); color: var(--accent-ink); border-radius: 12px; font-weight: 700; }
.saved .rm { display: block; margin: 8px auto 0; background: none; border: 0; color: var(--ink-soft); font-size: 12px; cursor: pointer; }
.saved .rm:hover { color: var(--bad); }
.sv { display: block; width: 100%; padding: 10px; border: 0; border-radius: 12px; background: var(--accent); color: var(--accent-ink); font-weight: 700; cursor: pointer; }
.sv.go { background: #0d0d0d; color: #f2f2f2; border: 1px solid var(--border); }
.sv.go:hover { border-color: var(--ink-soft); }
.saved tr.foco { border-color: var(--accent) !important; }
.modal .globe { display: grid !important; place-items: center; flex: none; width: 36px !important; height: 36px !important; padding: 0 !important; border: 0 !important; border-radius: 0 !important; background: none !important; color: var(--accent); box-shadow: none !important; outline: 0 !important; filter: none !important; animation: none !important; }
.modal .globe::before, .modal .globe::after { display: none !important; }
.modal .nob::before { display: none !important; }
.modal { background: var(--bg) !important; border: 1px solid var(--border) !important; }
.modal button, .modal a[download] { border-radius: 12px !important; }
.modal .pmt { display: none !important; }
.modal .pmx { display: flex !important; flex-wrap: wrap; gap: 8px !important; }
.modal .pmx > * { display: flex; align-items: baseline; gap: 7px; padding: 7px 14px !important; border-radius: 999px !important; background: var(--surface) !important; border: 1px solid var(--border) !important; min-height: 0 !important; }
.modal .pmx > * > * { margin: 0 !important; font-size: 12px !important; }
.modal .cxw { border: 0 !important; background: none !important; box-shadow: none !important; border-radius: 0 !important; overflow-x: hidden !important; }
:is(.modal,.saved) table.cx { display: block; width: 100% !important; min-width: 0 !important; border: 0 !important; background: none !important; }
:is(.modal,.saved) table.cx thead { display: none; }
:is(.modal,.saved) table.cx tbody { display: grid; grid-template-columns: repeat(auto-fill,minmax(min(290px,100%),1fr)); gap: 14px; }
:is(.modal,.saved) table.cx tr { display: grid; grid-template-columns: minmax(0,1fr) auto; grid-template-areas: "emp aval" "tel tel" "mail mail" "site site" "end end" "acao acao"; grid-template-rows: auto auto auto auto 1fr auto; gap: 10px; padding: 18px; background: var(--surface); border: 1px solid var(--border); border-radius: 22px; }
:is(.modal,.saved) table.cx tr[hidden] { display: none !important; }
:is(.modal,.saved) table.cx tr.full { display: block; grid-column: 1/-1; }
:is(.modal,.saved) table.cx td { display: block; width: auto !important; min-width: 0 !important; max-width: none !important; padding: 0 !important; border: 0 !important; background: none !important; text-align: left !important; white-space: normal !important; overflow-wrap: anywhere; font-size: 13px; }
:is(.modal,.saved) table.cx td.vazio { display: none; }
:is(.modal,.saved) table.cx .c-emp { grid-area: emp; font-size: 15px; }
:is(.modal,.saved) table.cx .c-aval { grid-area: aval; align-self: start; white-space: nowrap !important; padding: 5px 10px !important; border-radius: 999px; background: var(--surface-2) !important; }
:is(.modal,.saved) table.cx .c-aval::before { content: "★ "; color: var(--accent); }
:is(.modal,.saved) table.cx .c-tel { grid-area: tel; border-top: 1px solid var(--border) !important; padding-top: 12px !important; font-size: 18px; font-weight: 300; }
:is(.modal,.saved) table.cx .c-mail { grid-area: mail; }
:is(.modal,.saved) table.cx .c-site { grid-area: site; }
:is(.modal,.saved) table.cx .c-end { grid-area: end; color: var(--ink-soft); }
:is(.modal,.saved) table.cx .c-acao { grid-area: acao; }
:is(.modal,.saved) table.cx .c-acao > * { display: block; width: 100%; text-align: center; box-sizing: border-box; padding: 10px !important; }
.dash { display: grid; grid-template-columns: repeat(3,minmax(0,1fr)); gap: 12px; grid-column: 1/-1; width: 100%; margin-bottom: 12px; }
.dash > * { margin: 0 !important; grid-area: auto !important; min-width: 0; min-height: 0 !important; height: auto !important; padding: 16px 18px !important; border-radius: 22px; }
.dash h2, .dash h3 { font-size: 15px !important; margin: 0 0 8px !important; }
#activity-value, #trend-value, #quality-value { font-size: 28px !important; line-height: 1.1 !important; margin: 4px 0 !important; }
.dash #daily-chart, .dash #trend-chart, .dash #origin-chart, .dash #quality-chart { height: auto !important; min-height: 0 !important; }
.dash #daily-chart svg, .dash #trend-chart svg { width: 100%; height: 135px; }
.dash #origin-chart svg { display: block; width: 130px; height: 130px; margin: 0 auto; }
.dash #quality-chart svg { height: 56px; }
@media (max-width: 1000px) { .dash { grid-template-columns: repeat(2,minmax(0,1fr)); } }
@media (max-width: 700px) { .dash { grid-template-columns: 1fr; } }
.eqc { display: flex; flex-direction: column; }
.eqc #daily-chart, .eqc #trend-chart { margin-top: auto; width: 100%; }
.chart .bar { transform-box: fill-box; transform-origin: 50% 100%; }
@media (max-width: 700px) { .header-nav { order: 5; width: 100%; overflow-x: auto; } .version { display: none; } }
@media (max-width: 860px) { .auth { grid-template-columns: 1fr; } .auth-l { display: none; } }
@media (max-width: 700px) { .g2 { grid-template-columns: 1fr; } }
#place-back { display: none !important; }
.modal.place-view { padding: 0; gap: 0; }
.modal.place-view .modal-head { position: sticky; top: 0; z-index: 5; padding: 16px 24px; background: var(--bg); border-bottom: 1px solid var(--border); border-radius: 28px 28px 0 0; align-items: center; }
.modal.place-view .modal-title-wrap h2 { position: absolute; width: 1px; height: 1px; overflow: hidden; clip: rect(0 0 0 0); white-space: nowrap; }
#place-content { display: grid; gap: 16px; padding: 24px; }
.pv-hero { display: grid; grid-template-columns: 240px minmax(0,1fr); gap: 24px; align-items: start; }
.pv-cover { width: 240px; max-width: 100%; height: 180px; border-radius: 22px; overflow: hidden; background: var(--surface-2); border: 1px solid var(--border); }
.pv-cover img { display: block; width: 100%; height: 100%; object-fit: cover; }
.pv-cover.ph { display: grid; place-items: center; color: var(--accent); }
.pv-main { display: flex; flex-direction: column; gap: 12px; min-width: 0; }
.pv-cat { color: var(--ink-soft); font-size: 13px; }
.pv-title { margin: 0; font-size: clamp(26px,3.4vw,38px); font-weight: 300; line-height: 1.1; letter-spacing: -.02em; word-break: break-word; }
.pv-badges { display: flex; flex-wrap: wrap; gap: 8px; }
.pv-badge { padding: 6px 12px; border-radius: 999px; background: var(--surface-2); border: 1px solid var(--border); font-size: 13px; }
.pv-badge.star::before { content: "★ "; color: var(--accent); }
.pv-addr { margin: 0; color: var(--ink-soft); font-size: 14px; }
.pv-actions { display: flex; flex-wrap: wrap; gap: 8px; margin-top: auto; }
.pv-btn { display: inline-flex; align-items: center; padding: 10px 18px; border-radius: 999px; background: var(--surface-2); border: 1px solid var(--border); color: var(--ink); font-weight: 600; font-size: 13px; text-decoration: none; cursor: pointer; }
.pv-btn:hover { border-color: var(--ink-soft); }
.pv-btn.main { background: var(--accent); color: var(--accent-ink); border-color: transparent; }
.pv-grid { display: grid; grid-template-columns: repeat(2,minmax(0,1fr)); gap: 16px; align-items: start; }
.pv-col { display: grid; gap: 16px; min-width: 0; }
.pv-card { display: grid; gap: 12px; align-content: start; min-width: 0; padding: 20px; background: var(--surface); border: 1px solid var(--border); border-radius: 22px; }
.pv-card h3 { margin: 0; font-size: 15px; font-weight: 600; }
.pv-card p { margin: 0; color: var(--ink); line-height: 1.6; white-space: pre-wrap; word-break: break-word; }
.pv-row { display: grid; gap: 2px; min-width: 0; }
.pv-lbl { color: var(--ink-soft); font-size: 12px; }
.pv-row b { font-weight: 500; word-break: break-word; }
.pv-row a { color: var(--accent); text-decoration: none; word-break: break-all; }
.pv-row a:hover { text-decoration: underline; }
.pv-gs:empty { display: none; }
.pv-gallery { display: grid; grid-template-columns: repeat(auto-fill,240px); gap: 12px; }
.pv-gallery a { display: block; width: 240px; max-width: 100%; height: 180px; border-radius: 22px; overflow: hidden; background: var(--surface-2); border: 1px solid var(--border); }
.pv-gallery img { display: block; width: 100%; height: 100%; object-fit: cover; transition: transform .25s; }
.pv-gallery a:hover img { transform: scale(1.04); }
.pv-hours { display: grid; gap: 6px; }
.pv-hr { display: flex; justify-content: space-between; gap: 12px; padding: 8px 12px; border-radius: 12px; background: var(--surface-2); font-size: 13px; }
.pv-hr span { color: var(--ink-soft); }
.pv-hr b { font-weight: 500; text-align: right; }
.pv-hr.today { box-shadow: inset 0 0 0 1px var(--accent); }
.pv-hr.today span { color: var(--ink); }
.pv-chips { display: flex; flex-wrap: wrap; gap: 6px; }
.pv-chip { padding: 5px 11px; border-radius: 999px; background: var(--surface-2); border: 1px solid var(--border); font-size: 12px; }
.pv-social { display: grid; grid-template-columns: repeat(auto-fit,minmax(130px,1fr)); gap: 8px; }
.pv-soc { display: block; padding: 10px 12px; border-radius: 14px; background: var(--surface-2); border: 1px solid var(--border); color: var(--ink-soft); font-size: 13px; text-align: center; opacity: .5; text-decoration: none; }
a.pv-soc.on { opacity: 1; color: var(--ink); font-weight: 600; }
a.pv-soc.on:hover { border-color: var(--accent); color: var(--accent); }
.pv-links { display: flex; flex-wrap: wrap; gap: 8px; }
.pv-rate { display: grid; grid-template-columns: 48px 1fr 36px; gap: 10px; align-items: center; font-size: 12px; color: var(--ink-soft); }
.pv-track { height: 8px; border-radius: 999px; background: var(--surface-3); overflow: hidden; }
.pv-fill { height: 100%; border-radius: inherit; background: var(--accent); }
.pv-dist { display: grid; gap: 8px; }
.pv-rev { display: grid; gap: 4px; padding: 12px 14px; border-radius: 16px; background: var(--surface-2); }
.pv-rev strong { color: var(--accent); font-weight: 500; letter-spacing: 1px; }
.pv-rev small { color: var(--ink-soft); }
@media (max-width: 860px) { .pv-hero, .pv-grid { grid-template-columns: 1fr; } #place-content { padding: 16px; } .pv-gallery { grid-template-columns: repeat(auto-fill,minmax(150px,240px)); } .modal.place-view .modal-head { padding: 12px 16px; } }
.cfm { position: fixed; inset: 0; z-index: 120; display: grid; place-items: center; padding: 20px; background: rgba(0,0,0,.6); backdrop-filter: blur(6px); }
.cfm-card { width: min(400px,100%); padding: 28px; border-radius: 28px; background: var(--surface); border: 1px solid var(--border); box-shadow: 0 30px 80px rgba(0,0,0,.55); text-align: center; animation: cfmIn .18s ease-out; }
@keyframes cfmIn { from { opacity: 0; transform: translateY(8px) scale(.97); } to { opacity: 1; transform: none; } }
.cfm-ic { width: 56px; height: 56px; margin: 0 auto 16px; border-radius: 50%; display: grid; place-items: center; background: var(--surface-2); color: var(--bad); }
.cfm-card h2 { margin: 0 0 8px; font-size: 21px; font-weight: 500; }
.cfm-card p { margin: 0 0 22px; color: var(--ink-soft); font-size: 14px; line-height: 1.5; }
.cfm-act { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; }
.cfm-act button { padding: 12px; border-radius: 999px; font-weight: 700; font-size: 14px; cursor: pointer; border: 1px solid var(--border); background: var(--surface-2); color: var(--ink); }
.cfm-act button:hover { border-color: var(--ink-soft); }
.cfm-act .cfm-ok { background: var(--bad); border-color: transparent; color: #fff; }
.cfm-act .cfm-ok:hover { filter: brightness(1.1); }
.chip, .chip:has(input:checked), .chip.active, .chip.on, .chip.selected { border-width: 1px !important; outline-width: 1px !important; }
.chip:has(input:checked), .chip.active, .chip.on, .chip.selected { box-shadow: none !important; }
progress { display: none !important; }
.snk { position: relative; width: 100%; height: 30px; }
.snk canvas { display: block; width: 100%; height: 30px; }
.stx { font-size: 12px !important; line-height: 1.35 !important; }
.snk.ghost { position: absolute; pointer-events: none; z-index: 5; }
"""

AUTH = r"""
<svg class="defs" aria-hidden="true"><defs><pattern id="h" width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)"><rect class="hp" width="2.4" height="6"/></pattern></defs></svg>
<main class="auth" id="auth">
  <section class="auth-l">
    <div class="brand">@BRAND@<span class="brand-name">LeadMap</span></div>
    <div><h2 class="at">Encontre clientes em qualquer cidade.</h2>
    <p class="mu">Busque empresas no Google Maps, salve seus leads direto na sua conta e acompanhe tudo no banco de dados local.</p>
    <ul class="afeat">
      <li><span class="tick" aria-hidden="true">✓</span><div><b>Busca por cidade e segmento</b><span>Do bairro ao país, com raio e profundidade ajustáveis.</span></div></li>
      <li><span class="tick" aria-hidden="true">✓</span><div><b>E-mails, telefones e redes sociais</b><span>Extraídos do site de cada empresa, prontos para contato.</span></div></li>
      <li><span class="tick" aria-hidden="true">✓</span><div><b>Exporte em CSV</b><span>Planilha limpa para o seu CRM ou disparo.</span></div></li>
      <li><span class="tick" aria-hidden="true">✓</span><div><b>100% local e privado</b><span>Contas, jobs e leads ficam nesta máquina.</span></div></li>
    </ul></div>
    <svg class="chart ring" viewBox="0 0 160 160" aria-hidden="true">
      <circle class="dn1" cx="80" cy="80" r="60" fill="none" stroke-width="24" stroke-dasharray="167 400" transform="rotate(-90 80 80)"/>
      <circle class="dn2" cx="80" cy="80" r="60" fill="none" stroke-width="24" stroke-dasharray="102 400" stroke-dashoffset="-170" transform="rotate(-90 80 80)"/>
      <circle class="dn3" cx="80" cy="80" r="60" fill="none" stroke-width="24" stroke-dasharray="95 400" stroke-dashoffset="-275" transform="rotate(-90 80 80)"/>
    </svg>
  </section>
  <section class="auth-r"><div class="acard">
    <h2 id="ah">Entrar</h2><p class="mu" id="as">Acesse sua conta e seus leads salvos.</p>
    <div class="seg2"><button type="button" class="on" id="m-in">Entrar</button><button type="button" id="m-up">Criar conta</button></div>
    <form id="af" novalidate>
      <label class="fl" id="f-name" hidden>Nome<input class="fi" id="a-name" autocomplete="name" placeholder="Seu nome"></label>
      <label class="fl">E-mail<input class="fi" id="a-mail" type="email" autocomplete="email" placeholder="voce@empresa.com"></label>
      <label class="fl">Senha<input class="fi" id="a-pw" type="password" autocomplete="current-password" placeholder="Mínimo de 8 caracteres"></label>
      <label class="fl" id="f-pw2" hidden>Confirmar senha<input class="fi" id="a-pw2" type="password" autocomplete="new-password"></label>
      <label class="chip"><input type="checkbox" id="a-rem" checked>Manter conectado</label>
      <div class="rowb"><button class="btn-primary" id="a-go">Entrar</button><button type="button" class="btn2" id="a-eye">Mostrar senha</button></div>
      <p class="err" id="a-err" role="alert"></p>
    </form>
    <p class="mu">As contas, os jobs e os leads salvos ficam no banco de dados local desta máquina; cada conta só vê os próprios jobs e leads.</p>
  </div></section>
</main>
"""

AUTH = AUTH.replace("@BRAND@", BRAND)

MENU = r"""<div class="uw"><button type="button" class="avatar" id="av" aria-haspopup="true" aria-label="Conta">RL</button>
<div class="um" id="um" hidden><strong id="um-n"></strong><span class="mu" id="um-m"></span>
<button type="button" class="umb" id="um-cfg">Configurações da conta</button><button type="button" class="umb" id="um-key">Chave da API</button><button type="button" class="umb" id="out">Sair</button></div></div>"""

CONTA = r"""
<section id="view-conta" hidden aria-label="Conta"><div class="g2">
  <div class="panel"><h2>Perfil</h2>
    <div class="pbig"><div class="avatar" id="cp-av">RL</div><div><div class="mu">E-mail da conta</div><div id="cp-mail"></div></div></div>
    <div class="rowb"><button type="button" class="btn2" id="ph-up">Enviar foto</button><button type="button" class="btn2" id="ph-rm" hidden>Remover foto</button><span class="okm" id="ph-msg" role="status"></span></div>
    <input type="file" id="ph-f" accept="image/png,image/jpeg,image/webp" hidden>
    <label class="fl">Nome<input class="fi" id="cp-n" autocomplete="name"></label>
    <label class="fl">Empresa (opcional)<input class="fi" id="cp-c" autocomplete="organization"></label>
    <div class="mu">Cor do avatar</div>
    <div class="sws" id="sws"><button type="button" class="sw sw0" data-c="" aria-label="Verde-limão"></button><button type="button" class="sw sw1" data-c="#7be0b4" aria-label="Menta"></button><button type="button" class="sw sw2" data-c="#8ab4ff" aria-label="Azul"></button><button type="button" class="sw sw3" data-c="#ffb86b" aria-label="Laranja"></button><button type="button" class="sw sw4" data-c="#ff8fab" aria-label="Rosa"></button><button type="button" class="sw sw5" data-c="#d0a2ff" aria-label="Lilás"></button></div>
    <div class="rowb"><button type="button" class="btn-primary" id="cp-save">Salvar perfil</button><span class="okm" id="cp-msg" role="status"></span></div></div>
  <div class="panel"><h2>Preferências</h2>
    <label class="fl">Tema ao entrar<select class="fi" id="pf-th"><option value="dark">Escuro</option><option value="light">Claro</option></select></label>
    <label class="fl">Profundidade padrão<input class="fi" id="pf-depth" type="number" min="1" max="1000"></label>
    <div class="rowb"><button type="button" class="btn-primary" id="pf-go">Salvar preferências</button><span class="okm" id="pf-msg" role="status"></span></div>
    <h2 class="dh">Seus dados (Leads salvos)</h2>
    <div class="kv"><div><span class="mu">Leads salvos na conta</span><b id="dt-l">0</b></div></div>
    <div class="rowb"><button type="button" class="btn2" id="dt-clr">Limpar leads salvos</button></div>
    <p class="okm" id="dt-msg" role="status"></p></div>
  <div class="panel"><h2>Alterar senha</h2>
    <label class="fl">Senha atual<input class="fi" id="pw-c" type="password" autocomplete="current-password"></label>
    <label class="fl">Nova senha<input class="fi" id="pw-n" type="password" autocomplete="new-password"></label>
    <label class="fl">Confirmar nova senha<input class="fi" id="pw-n2" type="password" autocomplete="new-password"></label>
    <div class="rowb"><button type="button" class="btn-primary" id="pw-go">Atualizar senha</button><span class="okm" id="pw-msg" role="status"></span></div></div>
  <div class="panel"><h2>Alterar e-mail</h2>
    <label class="fl">Novo e-mail<input class="fi" id="em-n" type="email" autocomplete="email"></label>
    <label class="fl">Senha atual<input class="fi" id="em-p" type="password" autocomplete="current-password"></label>
    <div class="rowb"><button type="button" class="btn-primary" id="em-go">Atualizar e-mail</button><span class="okm" id="em-msg" role="status"></span></div>
    <h2 class="dh">Excluir conta</h2>
    <label class="fl">Senha para confirmar<input class="fi" id="dl-pw" type="password" autocomplete="current-password"></label>
    <div class="rowb"><button type="button" class="dng" id="dl-go">Excluir conta</button><span class="err" id="dl-msg" role="alert"></span></div></div>
</div></section>
"""

JS = r"""
/* ---- v3: contas, jobs por conta e leads salvos no SQLite ---- */
let currentUser = null;
let savedLeads = [];
let mode = 'in';
let delArm = false;

function nt(id, t, bad) { const m = $(id); if (!m) return; m.textContent = t; m.className = bad ? 'err' : 'okm'; }
function mailOk(m) { return /^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(m); }
function apiReq(method, path, body) {
  const h = {};
  if (key) h['X-API-Key'] = key;
  if (csrfToken && method !== 'GET' && method !== 'HEAD') h['X-CSRF-Token'] = csrfToken;
  if (body !== undefined) h['Content-Type'] = 'application/json';
  return fetch(path, {method, headers: h, credentials: 'same-origin', body: body !== undefined ? JSON.stringify(body) : undefined});
}
async function apiJson(method, path, body) {
  const r = await apiReq(method, path, body);
  let d = {};
  try { d = await r.json(); } catch (e) {}
  if (!r.ok) { const err = new Error(d.message || ('Erro HTTP ' + r.status)); err.status = r.status; throw err; }
  return d;
}
function setTab(tab) {
  if (openJobId) closeJobModal();
  activeTab = (tab === 'site' || tab === 'conta') ? tab : 'radar';
  $('view-radar').hidden = activeTab !== 'radar';
  $('view-site').hidden = activeTab !== 'site';
  $('view-conta').hidden = activeTab !== 'conta';
  ['radar', 'site'].forEach(t => ['tab-', 'header-tab-', 'nav-'].forEach(p => {
    const el = $(p + t);
    if (!el) return;
    el.classList.toggle('active', activeTab === t);
    if (el.hasAttribute('aria-selected')) el.setAttribute('aria-selected', String(activeTab === t));
  }));
  $('btn-back').hidden = activeTab === 'radar' && !openJobId;
  $('crumb-current').textContent = {radar: 'Radar', site: 'Leads', conta: 'Conta'}[activeTab];
  moveNav();
  eqPanels();
}
function paintAv(u, ini) {
  [$('av'), $('cp-av')].forEach(el => {
    if (!el) return;
    el.textContent = u.avatar_photo ? '' : ini;
    el.style.background = u.avatar_photo ? ('center/cover no-repeat url(' + u.avatar_photo + ')') : (u.avatar_color || '');
  });
  $('ph-rm').hidden = !u.avatar_photo;
}
function openApp(u) {
  if (!u) return false;
  currentUser = u;
  const ini = (u.name || '').split(/\s+/).filter(Boolean).map(w => w[0]).slice(0, 2).join('').toUpperCase() || 'RL';
  paintAv(u, ini);
  $('um-n').textContent = u.name || '';
  $('um-m').textContent = u.email || '';
  $('cp-mail').textContent = u.email || '';
  $('cp-n').value = u.name || '';
  $('cp-c').value = u.company || '';
  document.querySelectorAll('.sw').forEach(s => s.classList.toggle('on', s.dataset.c === (u.avatar_color || '')));
  const p = u.prefs || {};
  $('pf-th').value = p.theme || 'dark';
  $('pf-depth').value = p.depth || 5;
  ($('pf-th').value === 'light' ? $('theme-light') : $('theme-dark')).click();
  $('depth').value = p.depth || 5;
  document.body.classList.remove('locked');
  $('auth').hidden = true;
  $('af').reset();
  setMode('in');
  moveNav();
  eqPanels();
  renderSaved();
  return true;
}
function lockToAuth() {
  currentUser = null;
  csrfToken = '';
  savedLeads = [];
  document.body.classList.add('locked');
  $('auth').hidden = false;
  setTab('radar');
  renderSaved();
}
function setMode(m) {
  mode = m;
  $('m-in').classList.toggle('on', m === 'in');
  $('m-up').classList.toggle('on', m === 'up');
  $('f-name').hidden = $('f-pw2').hidden = m === 'in';
  $('ah').textContent = $('a-go').textContent = m === 'in' ? 'Entrar' : 'Criar conta';
  $('as').textContent = m === 'in' ? 'Acesse sua conta e seus leads salvos.' : 'Crie sua conta no banco de dados local.';
  $('a-err').textContent = '';
}
$('m-in').onclick = () => setMode('in');
$('m-up').onclick = () => setMode('up');
$('a-eye').onclick = () => {
  const s = $('a-pw').type === 'password';
  $('a-pw').type = $('a-pw2').type = s ? 'text' : 'password';
  $('a-eye').textContent = s ? 'Ocultar senha' : 'Mostrar senha';
};
$('af').addEventListener('submit', async e => {
  e.preventDefault();
  const er = $('a-err'), mail = $('a-mail').value.trim().toLowerCase(), pw = $('a-pw').value;
  if (!mailOk(mail)) { er.textContent = 'Digite um e-mail válido.'; return; }
  $('a-go').disabled = true;
  er.textContent = '';
  try {
    if (mode === 'up') {
      const nm = $('a-name').value.trim();
      if (nm.length < 2) { er.textContent = 'Informe seu nome.'; return; }
      if (pw.length < 8) { er.textContent = 'A senha precisa ter ao menos 8 caracteres.'; return; }
      if (pw !== $('a-pw2').value) { er.textContent = 'As senhas não coincidem.'; return; }
      const res = await apiJson('POST', '/api/v1/auth/register', {name: nm, email: mail, password: pw, remember: $('a-rem').checked});
      csrfToken = res.csrf_token || '';
      openApp(res.user);
      await loadSavedLeads();
    } else {
      const res = await apiJson('POST', '/api/v1/auth/login', {email: mail, password: pw, remember: $('a-rem').checked});
      csrfToken = res.csrf_token || '';
      openApp(res.user);
      await loadSavedLeads();
    }
  } catch (err) {
    er.textContent = err.message || 'Não foi possível autenticar.';
  } finally {
    $('a-go').disabled = false;
  }
});
$('av').onclick = () => { $('um').hidden = !$('um').hidden; };
document.addEventListener('click', e => {
  if (!e.target.closest('.uw')) $('um').hidden = true;
  if (e.target.closest('.umb')) $('um').hidden = true;
});
$('um-cfg').onclick = () => setTab('conta');
$('um-key').onclick = () => $('nav-key').click();
$('out').onclick = async () => {
  try { await apiJson('POST', '/api/v1/auth/logout', {}); } catch (e) {}
  lockToAuth();
};

$('sws').addEventListener('click', e => {
  const s = e.target.closest('.sw');
  if (!s) return;
  document.querySelectorAll('.sw').forEach(x => x.classList.toggle('on', x === s));
});
$('cp-save').onclick = async () => {
  const nm = $('cp-n').value.trim();
  if (nm.length < 2) return nt('cp-msg', 'Informe seu nome.', 1);
  const sw = document.querySelector('.sw.on');
  try {
    const res = await apiJson('PATCH', '/api/v1/auth/profile', {
      name: nm,
      company: $('cp-c').value.trim(),
      avatar_color: sw ? sw.dataset.c : ''
    });
    openApp(res.user);
    setTab('conta');
    nt('cp-msg', 'Perfil salvo no banco de dados.');
  } catch (err) {
    nt('cp-msg', err.message, 1);
  }
};
$('pf-go').onclick = async () => {
  const depth = Math.min(1000, Math.max(1, +$('pf-depth').value || 5));
  try {
    const res = await apiJson('PATCH', '/api/v1/auth/preferences', {theme: $('pf-th').value, depth});
    openApp(res.user);
    setTab('conta');
    nt('pf-msg', 'Preferências salvas.');
  } catch (err) {
    nt('pf-msg', err.message, 1);
  }
};
$('pw-go').onclick = async () => {
  const n = $('pw-n').value;
  if (n.length < 8) return nt('pw-msg', 'A nova senha precisa ter ao menos 8 caracteres.', 1);
  if (n !== $('pw-n2').value) return nt('pw-msg', 'As senhas não coincidem.', 1);
  try {
    await apiJson('POST', '/api/v1/auth/password', {current_password: $('pw-c').value, new_password: n});
    ['pw-c', 'pw-n', 'pw-n2'].forEach(i => $(i).value = '');
    nt('pw-msg', 'Senha atualizada.');
  } catch (err) {
    nt('pw-msg', err.message, 1);
  }
};
$('em-go').onclick = async () => {
  const nm = $('em-n').value.trim().toLowerCase();
  if (!mailOk(nm)) return nt('em-msg', 'Digite um e-mail válido.', 1);
  try {
    const res = await apiJson('POST', '/api/v1/auth/email', {new_email: nm, current_password: $('em-p').value});
    $('em-n').value = $('em-p').value = '';
    openApp(res.user);
    setTab('conta');
    nt('em-msg', 'E-mail atualizado.');
  } catch (err) {
    nt('em-msg', err.message, 1);
  }
};
$('dl-go').onclick = async () => {
  const pw = $('dl-pw').value;
  if (!pw) return nt('dl-msg', 'Informe sua senha.', 1);
  if (!delArm) { delArm = true; $('dl-go').textContent = 'Confirmar exclusão'; return nt('dl-msg', 'Clique de novo para apagar a conta.', 1); }
  try {
    await apiJson('DELETE', '/api/v1/auth/account', {password: pw});
    delArm = false;
    $('dl-go').textContent = 'Excluir conta';
    $('dl-pw').value = '';
    $('dl-msg').textContent = '';
    lockToAuth();
  } catch (err) {
    delArm = false;
    $('dl-go').textContent = 'Excluir conta';
    nt('dl-msg', err.message, 1);
  }
};
$('ph-up').onclick = () => $('ph-f').click();
$('ph-f').onchange = e => {
  const f = e.target.files[0];
  e.target.value = '';
  if (!f) return;
  if (!/^image\/(png|jpeg|webp)$/.test(f.type)) return nt('ph-msg', 'Use PNG, JPG ou WEBP.', 1);
  if (f.size > 8e6) return nt('ph-msg', 'A imagem precisa ter até 8 MB.', 1);
  const rd = new FileReader();
  rd.onerror = () => nt('ph-msg', 'Não foi possível ler a imagem.', 1);
  rd.onload = () => {
    const img = new Image();
    img.onerror = rd.onerror;
    img.onload = async () => {
      const S = 256, c = document.createElement('canvas');
      c.width = c.height = S;
      const m = Math.min(img.width, img.height);
      c.getContext('2d').drawImage(img, (img.width - m) / 2, (img.height - m) / 2, m, m, 0, 0, S, S);
      try {
        const res = await apiJson('PATCH', '/api/v1/auth/profile', {avatar_photo: c.toDataURL('image/jpeg', .85)});
        openApp(res.user);
        setTab('conta');
        nt('ph-msg', 'Foto salva.');
      } catch (err) {
        nt('ph-msg', err.message, 1);
      }
    };
    img.src = rd.result;
  };
  rd.readAsDataURL(f);
};
$('ph-rm').onclick = async () => {
  try {
    const res = await apiJson('PATCH', '/api/v1/auth/profile', {avatar_photo: ''});
    openApp(res.user);
    setTab('conta');
    nt('ph-msg', 'Foto removida.');
  } catch (err) {
    nt('ph-msg', err.message, 1);
  }
};

/* animações e gráficos em SVG (sem .innerHTML) */
const NUM = {}, EASE = 'cubic-bezier(.22,1,.36,1)';
let lastBar = [], lastDay = null, lastPt = null, lastSig = '';
function anim(el, frames, ms) { if (el && el.animate) el.animate(frames, {duration: ms || 450, easing: EASE}); }
function roll(k, el, to, suf) {
  const n = NUM[k] || (NUM[k] = {v: 0, to: null, raf: 0});
  n.el = el; n.suf = suf || '';
  const put = () => { n.el.textContent = Math.round(n.v) + n.suf; };
  if (n.to === to) { put(); return; }
  cancelAnimationFrame(n.raf); n.to = to; put();
  const d = Math.abs(to - n.v), inc = Math.max(1, Math.ceil(d / 120)), wait = Math.max(16, Math.min(80, 800 / (d || 1)));
  let last = performance.now();
  const step = t => {
    if (t - last >= wait - 2) { last = t; n.v = n.v < to ? Math.min(to, n.v + inc) : Math.max(to, n.v - inc); put(); }
    if (n.v !== to) n.raf = requestAnimationFrame(step);
  };
  if (d) { anim(el, [{opacity: .35}, {opacity: 1}], 400); n.raf = requestAnimationFrame(step); }
}
function eqPanels() {
  const a = $('daily-chart'), b = $('trend-chart');
  if (!a || !b) return;
  let root = a.parentElement;
  while (root && !root.contains(b)) root = root.parentElement;
  if (!root) return;
  const top = el => { while (el.parentElement !== root) el = el.parentElement; return el; }, x = top(a), y = top(b);
  if (x === y) return;
  [x, y].forEach(c => { c.classList.add('eqc'); c.style.minHeight = ''; });
  if (!x.offsetHeight || x.offsetTop !== y.offsetTop) return;
  const h = Math.max(x.offsetHeight, y.offsetHeight) + 'px';
  x.style.minHeight = y.style.minHeight = h;
}
window.addEventListener('resize', eqPanels);
if (document.fonts) document.fonts.ready.then(eqPanels);

let selDay = new Date().getDay();
const DN = ['Dom', 'Seg', 'Ter', 'Qua', 'Qui', 'Sex', 'Sáb'];
function smooth(p) {
  let d = 'M' + p[0][0] + ',' + p[0][1];
  for (let i = 0; i < p.length - 1; i++) {
    const a = p[i - 1] || p[i], b = p[i], c = p[i + 1], e = p[i + 2] || c;
    d += ' C' + (b[0] + (c[0] - a[0]) / 6) + ',' + (b[1] + (c[1] - a[1]) / 6) + ' ' + (c[0] - (e[0] - b[0]) / 6) + ',' + (c[1] - (e[1] - b[1]) / 6) + ' ' + c[0] + ',' + c[1];
  }
  return d;
}
document.addEventListener('click', e => { const d = e.target.closest('.dc'); if (d) { selDay = +d.dataset.d; renderRadarInsights(); } });
function svgNode(tag, attrs, text) {
  const n = svgEl(tag, attrs || {});
  if (text !== undefined) n.textContent = String(text);
  return n;
}
function renderRadarInsights() {
  const R = dashboardRows, SK = ['instagram', 'facebook', 'linkedin', 'tiktok', 'youtube', 'x'];
  const has = (r, ks) => ks.some(k => String(r[k] || '').trim());
  const places = allJobs.reduce((s, j) => s + Number((j.Progress || {}).places || 0), 0);
  const em = R.filter(r => has(r, ['emails'])).length, so = R.filter(r => has(r, SK)).length;
  const ct = R.filter(r => has(r, ['emails', 'phone', 'website'].concat(SK))).length, ot = Math.max(places - em - so, 0);
  const t = em + so + ot, C = 2 * Math.PI * 60;
  const dSvg = svgNode('svg', {class: 'chart dsv', viewBox: '0 0 160 160', role: 'img', 'aria-label': 'Origem dos contatos'});
  if (!t) dSvg.append(svgNode('circle', {class: 'dn3', cx: 80, cy: 80, r: 60, fill: 'none', 'stroke-width': 24}));
  else {
    let off = 0;
    [[em, 'dn1'], [so, 'dn2'], [ot, 'dn3']].forEach(([v, c]) => {
      const L = v / t * C;
      if (L > 0) dSvg.append(svgNode('circle', {class: c, cx: 80, cy: 80, r: 60, fill: 'none', 'stroke-width': 24, 'stroke-dasharray': Math.max(0, L - 3) + ' ' + C, 'stroke-dashoffset': String(-off), transform: 'rotate(-90 80 80)'}));
      off += L;
    });
  }
  dSvg.append(svgNode('text', {class: 'dct', x: 80, y: 82, 'text-anchor': 'middle'}, places), svgNode('text', {x: 80, y: 98, 'text-anchor': 'middle'}, 'Total de lugares'));
  $('origin-chart').replaceChildren(dSvg);

  const by = Array(7).fill(0);
  allJobs.forEach(j => { const dt = new Date(j.Date); if (isNaN(dt)) return; by[dt.getDay()] += radarMetric === 'emails' ? R.filter(r => r._job === j.ID && String(r.emails || '').trim()).length : Number((j.Progress || {}).places || 0); });
  const mx = Math.max(...by, 1);
  roll('act', $('activity-value'), by[selDay]);
  const bSvg = svgNode('svg', {class: 'chart', viewBox: '0 0 300 150', role: 'img', 'aria-label': 'Coleta por dia da semana'});
  by.forEach((v, i) => {
    const x = 21.4 + i * 42.86, h = Math.max(v ? 8 : 3, v / mx * 92), on = i === selDay;
    const g = svgNode('g', {class: 'dc', 'data-d': i});
    g.append(svgNode('rect', {class: 'bar ' + (on ? 'bon' : 'boff'), x: x - 13, y: 112 - h, width: 26, height: h, rx: 9}),
      svgNode('text', {x, y: 134, 'text-anchor': 'middle', class: on ? 'sel' : ''}, DN[i]),
      svgNode('rect', {x: x - 21, y: 0, width: 42, height: 140, fill: 'transparent'}));
    bSvg.append(g);
  });
  $('daily-chart').replaceChildren(bSvg);

  const picked = lastDay !== null && lastDay !== selDay;
  [...$('daily-chart').querySelectorAll('.bar')].forEach((el, i) => {
    const h = +el.getAttribute('height'), old = lastBar[i] === undefined ? 0 : lastBar[i];
    if (picked && i === selDay) {
      const from = lastBar[lastDay] || h, g = el.parentNode;
      g.parentNode.appendChild(g);
      anim(el, [{transform: 'translateX(' + ((lastDay - i) * 42.86) + 'px) scaleY(' + (from / h) + ')'}, {transform: 'translateX(0px) scaleY(1)'}], 500);
    } else if (old !== h) anim(el, [{transform: 'scaleY(' + (old / h) + ')'}, {transform: 'scaleY(1)'}], 550);
    lastBar[i] = h;
  });

  const pts = by.map((v, i) => [14 + i * 292 / 6, 100 - v / mx * 76]), sp = pts[selDay];
  const lSvg = svgNode('svg', {class: 'chart', viewBox: '0 0 320 140', role: 'img', 'aria-label': 'Tendência semanal'});
  const cur = svgNode('g', {class: 'cur'});
  cur.append(svgNode('line', {class: 'vl', x1: sp[0], x2: sp[0], y1: sp[1], y2: 112}),
    svgNode('circle', {class: 'mk', cx: sp[0], cy: sp[1], r: 5}),
    svgNode('rect', {class: 'tip', x: sp[0] - 20, y: sp[1] - 32, width: 40, height: 22, rx: 11}),
    svgNode('text', {class: 'tipt', x: sp[0], y: sp[1] - 17, 'text-anchor': 'middle'}, by[selDay]));
  lSvg.append(svgNode('path', {class: 'arf', d: smooth(pts) + ' L' + pts[6][0] + ',110 L' + pts[0][0] + ',110Z'}),
    svgNode('path', {class: 'ln', d: smooth(pts)}), cur);
  pts.forEach((p, i) => {
    const g = svgNode('g', {class: 'dc', 'data-d': i});
    g.append(svgNode('text', {x: p[0], y: 132, 'text-anchor': 'middle', class: i === selDay ? 'sel' : ''}, DN[i]),
      svgNode('rect', {x: p[0] - 20, y: 0, width: 40, height: 140, fill: 'transparent'}));
    lSvg.append(g);
  });
  $('trend-chart').replaceChildren(lSvg);
  const tc = $('trend-chart'), sig = by.join();
  roll('tip', tc.querySelector('.tipt'), by[selDay]);
  if (lastPt && (lastPt[0] !== sp[0] || lastPt[1] !== sp[1])) anim(tc.querySelector('.cur'), [{transform: 'translate(' + (lastPt[0] - sp[0]) + 'px,' + (lastPt[1] - sp[1]) + 'px)'}, {transform: 'translate(0px,0px)'}]);
  if (sig !== lastSig) tc.querySelectorAll('.ln,.arf').forEach(el => anim(el, [{opacity: 0}, {opacity: el.classList.contains('arf') ? .7 : 1}], 600));
  lastPt = sp; lastSig = sig; lastDay = selDay;

  roll('trend', $('trend-value'), Math.round(by.reduce((a, c) => a + c, 0) / 7));
  const q = R.length ? Math.round(ct * 100 / R.length) : 0;
  roll('qual', $('quality-value'), q, '%');
  const qSvg = svgNode('svg', {class: 'chart', viewBox: '0 0 150 70', 'aria-hidden': 'true'});
  for (let i = 0; i < 22; i++) {
    const h = 10 + 54 * Math.abs(Math.sin(i * 1.7 + q * .35));
    qSvg.append(svgNode('rect', {class: i % 4 === 1 ? 'eqa' : 'eqb', x: i * 6.8, y: 35 - h / 2, width: 3.6, height: h, rx: 1.8}));
  }
  $('quality-chart').replaceChildren(qSvg);
  const noMail = R.length - em, pw = allJobs.some(j => (j.Data || {}).browser_sites);
  $('radar-insight-text').textContent = !R.length ? 'Inicie uma extração para ver sugestões.' : (noMail > 0 && !pw) ? noMail + ' leads sem e-mail. Ative Renderizar sites (Playwright) para tentar de novo.' : ct + ' de ' + R.length + ' leads têm algum contato disponível.';
  eqPanels();
}

function moveNav() {
  const n = document.querySelector('.header-nav');
  if (!n) return;
  const a = n.querySelector('.seg-btn.active');
  let p = n.querySelector('.nav-pill');
  if (!p) { p = document.createElement('span'); p.className = 'nav-pill'; p.setAttribute('aria-hidden', 'true'); n.prepend(p); }
  if (!a || !a.offsetWidth) { p.style.opacity = a ? '' : '0'; return; }
  p.style.opacity = '1'; p.style.width = a.offsetWidth + 'px'; p.style.transform = 'translateX(' + a.offsetLeft + 'px)';
}
window.addEventListener('resize', moveNav);
if (document.fonts) document.fonts.ready.then(moveNav);

(function () {
  const t = [...document.querySelectorAll('h1,h2,h3')].find(h => h.textContent.trim() === 'Leads coletados');
  let el = t && t.parentElement;
  while (el && el !== document.body && !el.querySelector('table')) el = el.parentElement;
  if (el && el !== document.body) el.classList.add('gone');
})();
(function () {
  const view = $('view-site');
  const els = ['daily-chart', 'trend-chart', 'origin-chart', 'radar-insight-text', 'quality-chart'].map($);
  if (!view || els.some(e => !e)) return;
  const cards = els.map(el => {
    let c = el, p;
    while ((p = c.parentElement) && p !== document.body && p.tagName !== 'MAIN' && !/^view-/.test(p.id) && !p.querySelector('form,table,#depth') && !els.some(o => o !== el && p.contains(o))) c = p;
    return c;
  });
  const olds = cards.map(c => c.parentElement), dash = document.createElement('div');
  dash.className = 'dash'; cards[3].classList.add('gone'); cards[4].classList.add('gone'); dash.append(...cards); view.prepend(dash);
  olds.forEach(o => { while (o && o !== document.body && !o.children.length && !/^view-/.test(o.id)) { o.classList.add('gone'); o = o.parentElement; } });
})();

/* ---- Leads salvos na conta (SQLite) ---- */
const web = u => /^https?:\/\//i.test(u || '') ? u : '';
const mk = (tag, cls, txt) => { const e = document.createElement(tag); if (cls) e.className = cls; if (txt) e.textContent = txt; return e; };
const linkEl = (href, txt, cls) => { const a = mk('a', cls, txt); a.href = href; a.target = '_blank'; a.rel = 'noopener noreferrer'; return a; };
function rowKeyOf(r) {
  const id = String(r.data_id || r.place_id || r.link || '').trim();
  if (id) return id;
  const t = String(r.title || '').trim(), a = String(displayAddress(r) || '').trim();
  return (t && a ? t + '|' + a : t);
}
function leadKeyOf(d) { return d.place_key || rowKeyOf(d); }
function isRowSaved(r) {
  const pk = rowKeyOf(r);
  return !!pk && savedLeads.some(x => leadKeyOf(x) === pk);
}
async function loadSavedLeads() {
  if (!currentUser) { savedLeads = []; renderSaved(); return; }
  try {
    const res = await apiJson('GET', '/api/v1/leads');
    savedLeads = res.leads || [];
    renderSaved();
    document.querySelectorAll('.modal').forEach(addSave);
  } catch (e) {}
}
async function saveRowsToAccount(rows, jobId, jobName) {
  if (!currentUser) return say('Entre em uma conta para salvar leads.', 'bad');
  if (!rows || !rows.length) return;
  const res = await apiJson('POST', '/api/v1/leads', {job_id: jobId || '', job_name: jobName || '', leads: rows});
  savedLeads = res.leads || [];
  renderSaved();
  document.querySelectorAll('.modal').forEach(addSave);
  return res;
}
async function downloadSavedLeads(fmt) {
  const r = await apiReq('GET', '/api/v1/leads/download?format=' + fmt);
  if (!r.ok) return nt('dt-msg', 'Não foi possível baixar os leads salvos.', 1);
  const a = document.createElement('a');
  a.href = URL.createObjectURL(await r.blob());
  a.download = fmt === 'leads' ? 'leads-salvos.csv' : (fmt === 'json' ? 'leads-salvos.json' : 'leads-salvos-completo.csv');
  document.body.appendChild(a); a.click(); a.remove();
}
function findRow(nome, end) {
  const m = r => (r.title || '') === nome && (displayAddress(r) || '') === end;
  return openJobRows.find(m) || dashboardRows.find(m) || null;
}
function readLead(tr, orig) {
  const q = c => tr.querySelector('.' + c), txt = c => { const t = q(c) ? q(c).textContent.trim() : ''; return /^[—–-]?$/.test(t) ? '' : t; };
  const emp = q('c-emp'), parts = [];
  if (emp) { const w = document.createTreeWalker(emp, NodeFilter.SHOW_TEXT); let n; while ((n = w.nextNode())) { const t = n.textContent.trim(); if (t) parts.push(t); } }
  const img = emp && emp.querySelector('img'), nome = parts[0] || '', end = txt('c-end');
  const raw = findRow(nome, end);
  if (raw) return raw;
  return {
    title: nome, category: parts.slice(1).join(' '), thumbnail: img ? web(img.src) : '',
    review_rating: txt('c-aval'), phone: txt('c-tel'), emails: txt('c-mail'), address: end,
    website: q('c-site') && q('c-site').querySelector('a[href]') ? web(q('c-site').querySelector('a[href]').href) : '',
    link: web(orig.getAttribute('href')) || ('https://www.google.com/maps/search/?api=1&query=' + encodeURIComponent(end.includes(nome) ? end : nome + ' ' + end))
  };
}
function addSave(m) {
  m.querySelectorAll('table.cx tbody tr').forEach(tr => {
    const orig = [...tr.querySelectorAll('a,button')].find(b => b.textContent.trim() === 'Ver estabelecimento');
    if (!orig) return;
    let b = tr.querySelector('.sv');
    const row = readLead(tr, orig);
    if (!b) {
      b = mk('button', 'sv'); b.type = 'button'; orig.classList.add('gone'); orig.parentElement.append(b);
      b.onclick = async e => {
        e.stopPropagation();
        const cur = readLead(tr, orig);
        if (isRowSaved(cur)) { goLead(leadKeyOf(cur)); return; }
        b.disabled = true;
        try {
          const j = allJobs.find(x => x.ID === openJobId);
          await saveRowsToAccount([cur], openJobId || '', j ? j.Name : '');
          addSave(m);
        } catch (err) {
          say(err.message, 'bad');
        } finally {
          b.disabled = false;
        }
      };
    }
    const has = isRowSaved(row), label = has ? 'Ir até o lead' : 'Salvar Lead';
    if (b.textContent !== label) b.textContent = label;
    b.classList.toggle('go', has);
  });
}
function goLead(k) {
  setTab('site');
  setTimeout(() => {
    const tr = [...document.querySelectorAll('.saved tr')].find(r => r.dataset.key === k);
    if (!tr) return;
    tr.scrollIntoView({behavior: 'smooth', block: 'center'});
    tr.classList.add('foco');
    setTimeout(() => tr.classList.remove('foco'), 2500);
  }, 350);
}
function savedCard(d) {
  const tr = mk('tr'); tr.dataset.key = leadKeyOf(d);
  const cell = (c, t) => { const td = mk('td', c, t); if (!t) td.classList.add('vazio'); tr.append(td); return td; };
  const emp = mk('td', 'c-emp'), box = mk('div', 'semp'), nm = mk('div');
  if (web(d.thumbnail)) { const i = mk('img'); i.src = d.thumbnail; i.alt = ''; box.append(i); }
  nm.append(mk('b', '', d.title || 'Sem nome'), mk('small', '', d.category || ''));
  box.append(nm); emp.append(box); tr.append(emp);
  cell('c-aval', d.review_rating ? String(d.review_rating) : '');
  cell('c-tel', d.phone || '');
  cell('c-mail', d.emails || '');
  const st = mk('td', 'c-site');
  if (web(d.website)) st.append(linkEl(d.website, d.website.replace(/^https?:\/\//i, '').slice(0, 36)));
  [['instagram', 'IG'], ['facebook', 'FB'], ['linkedin', 'LI'], ['tiktok', 'TT'], ['youtube', 'YT'], ['x', 'X']].forEach(([k, l]) => {
    const u = web(String(d[k] || '').split(/[,\s]+/).find(Boolean) || '');
    if (u) st.append(linkEl(u, l));
  });
  if (!st.children.length) st.classList.add('vazio');
  tr.append(st);
  cell('c-end', displayAddress(d) || '');
  const ac = mk('td', 'c-acao'), rm = mk('button', 'rm', 'Remover'); rm.type = 'button';
  rm.onclick = async () => {
    if (!(await pvConfirm('Remover este lead?', 'Ele sai da sua lista de leads salvos na conta.', 'Remover'))) return;
    try {
      await apiJson('DELETE', '/api/v1/leads/' + d.id);
      await loadSavedLeads();
    } catch (err) {
      say(err.message, 'bad');
    }
  };
  const vd = mk('button', 'sv', 'Ver detalhes'); vd.type = 'button';
  vd.onclick = () => openPlaceView(d);
  ac.append(vd, rm); tr.append(ac); return tr;
}
function renderSaved() {
  if ($('dt-l')) $('dt-l').textContent = String(savedLeads.length);
  const view = $('view-site');
  if (!view) return;
  let sec = view.querySelector('.saved');
  if (!sec) { sec = mk('div', 'saved'); const d = view.querySelector('.dash'); if (d) d.after(sec); else view.prepend(sec); }
  const bar = mk('div', 'saved-bar'), h = mk('h2', '', 'Leads Salvos');
  bar.append(h);
  if (!savedLeads.length) {
    sec.replaceChildren(bar, mk('p', 'mu', 'Nenhum lead salvo ainda nesta conta. Abra uma pesquisa e clique em Salvar Lead.'));
    return;
  }
  const t = mk('table', 'cx'), body = mk('tbody');
  savedLeads.forEach(d => body.append(savedCard(d)));
  t.append(body); sec.replaceChildren(bar, t);
}

$('dt-clr').onclick = async () => {
  if (!savedLeads.length) return nt('dt-msg', 'Nenhum lead salvo para limpar.');
  if (!(await pvConfirm('Limpar todos os leads salvos?', 'Todos os leads salvos nesta conta serão removidos. Os jobs continuam intactos.', 'Limpar'))) return;
  try {
    await apiJson('DELETE', '/api/v1/leads');
    await loadSavedLeads();
    nt('dt-msg', 'Leads salvos removidos.');
  } catch (err) {
    nt('dt-msg', err.message, 1);
  }
};

/* marca a janela da pesquisa para o novo visual (sem .innerHTML) */
(function () {
  const COL = {'empresa': 'c-emp', 'telefone': 'c-tel', 'e-mail': 'c-mail', 'site e redes': 'c-site', 'avaliação': 'c-aval', 'endereço': 'c-end'};
  const ball = (cs, w, h) => w >= 24 && w <= 60 && Math.abs(w - h) < 3 && parseFloat(cs.borderTopLeftRadius) > 0 && (cs.backgroundImage.includes('gradient') || cs.boxShadow !== 'none');
  function makeGlobe() {
    return makeIcon([['circle', {cx: 12, cy: 12, r: 9}], ['ellipse', {cx: 12, cy: 12, rx: 4, ry: 9}], ['path', {d: 'M3 12h18'}]], 36);
  }
  function globe(m) {
    if (m.querySelector('.globe')) return;
    for (const e of m.querySelectorAll('div,span,i,b')) {
      if (e.closest('table,button,a,label')) continue;
      if (!e.children.length && !e.textContent.trim() && ball(getComputedStyle(e), e.offsetWidth, e.offsetHeight)) {
        e.classList.add('globe'); e.replaceChildren(makeGlobe()); return;
      }
      const b = getComputedStyle(e, '::before');
      if (b.content !== 'none' && ball(b, parseFloat(b.width), parseFloat(b.height))) {
        const g = document.createElement('span'); g.className = 'globe'; g.append(makeGlobe()); e.classList.add('nob'); e.prepend(g); return;
      }
    }
  }
  function dress() {
    document.querySelectorAll('.modal').forEach(m => {
      globe(m);
      m.querySelectorAll('table').forEach(t => {
        const hs = [...t.querySelectorAll('thead th')].map(h => h.textContent.trim().toLowerCase());
        if (!hs.includes('empresa') || !hs.includes('telefone')) return;
        t.classList.add('cx'); t.parentElement.classList.add('cxw');
        t.querySelectorAll('tbody tr').forEach(r => {
          const c = [...r.children];
          if (c.length < hs.length) { r.classList.add('full'); return; }
          c.forEach((td, i) => {
            td.classList.add(COL[hs[i]] || 'c-acao');
            td.classList.toggle('vazio', /^[—–-]?$/.test(td.textContent.trim()) && !td.querySelector('a,button,img'));
          });
        });
      });
      addSave(m);
      m.querySelectorAll('*').forEach(e => {
        if (!e.children.length && e.textContent.trim() === 'Parâmetros da pesquisa' && e.nextElementSibling) {
          e.classList.add('pmt'); e.nextElementSibling.classList.add('pmx');
        }
      });
    });
  }
  let wait = 0;
  new MutationObserver(() => { if (!wait) wait = requestAnimationFrame(() => { wait = 0; dress(); }); })
    .observe(document.body, {childList: true, subtree: true, characterData: true, attributes: true, attributeFilter: ['hidden']});
  dress();
})();

renderRadarInsights();
renderSaved();
(async function bootSession() {
  try {
    const res = await apiJson('GET', '/api/v1/auth/me');
    csrfToken = res.csrf_token || '';
    openApp(res.user);
    await loadSavedLeads();
  } catch (e) {
    lockToAuth();
  }
})();
requestAnimationFrame(moveNav);

/* página de informações do estabelecimento (sem .innerHTML) */
$('place-close').textContent = 'Fechar';
let pvLast = null;
const pvRe = /^(https:\/\/[^\/]*googleusercontent\.com\/.+?)=[^\/=]*$/;
function pvKey(u) { const m = u.match(pvRe); return m ? m[1] : u.split(/[?#]/)[0]; }
function pvBig(u) { const m = u.match(pvRe); return m ? m[1] + '=w640-h480-k-no' : u; }
function pvPics(list) {
  const seen = new Set(), out = [];
  list.forEach(u => { if (!/^https:\/\//i.test(String(u || ''))) return; const k = pvKey(u); if (seen.has(k)) return; seen.add(k); out.push(pvBig(u)); });
  return out;
}
function pvHash(u) {
  return new Promise(res => {
    const im = new Image(); im.crossOrigin = 'anonymous'; im.referrerPolicy = 'no-referrer';
    im.onload = () => {
      try {
        const c = document.createElement('canvas'); c.width = 9; c.height = 8;
        const x = c.getContext('2d'); x.drawImage(im, 0, 0, 9, 8);
        const d = x.getImageData(0, 0, 9, 8).data, g = [];
        for (let i = 0; i < 72; i++) g.push(d[i * 4] * .3 + d[i * 4 + 1] * .59 + d[i * 4 + 2] * .11);
        let h = '';
        for (let y = 0; y < 8; y++) for (let k = 0; k < 8; k++) h += g[y * 9 + k] > g[y * 9 + k + 1] ? '1' : '0';
        res(h);
      } catch (e) { res(null); }
    };
    im.onerror = () => res(null); im.src = u;
  });
}
async function pvUnique(urls) {
  const hs = await Promise.all(urls.map(pvHash)), keep = [];
  urls.forEach((u, i) => {
    const h = hs[i];
    if (h && keep.some(j => hs[j] && [...h].filter((c, k) => c !== hs[j][k]).length <= 10)) return;
    keep.push(i);
  });
  return keep.map(i => urls[i]);
}
function renderPlaceView(r) {
  if (pvLast === r && !$('place-view').hidden) return;
  pvLast = r;
  const el = (t, c, x) => { const e = document.createElement(t); if (c) e.className = c; if (x != null && x !== '') e.textContent = x; return e; };
  const A = (href, txt, c) => { const a = el('a', c, txt); a.href = href; a.target = '_blank'; a.rel = 'noopener noreferrer'; return a; };
  const card = (title, ...kids) => { const c = el('section', 'pv-card'); c.append(el('h3', '', title)); kids.filter(Boolean).forEach(k => c.append(k)); return c; };
  const row = (label, val) => { const d = el('div', 'pv-row'); d.append(el('span', 'pv-lbl', label)); d.append(val instanceof Node ? val : el('b', '', textOrDash(val))); return d; };
  const L = v => { const p = parseJsonValue(v, []); return Array.isArray(p) ? p : []; };
  const title = r.title || 'Estabelecimento sem nome', addr = displayAddress(r);
  const pics = pvPics([r.thumbnail].concat(parseImageList(r.images))), cover = pics[0] || '';
  $('place-title').textContent = title;
  const root = $('place-content'); root.replaceChildren();

  const hero = el('div', 'pv-hero'), cv = el('div', 'pv-cover');
  if (cover) { const im = el('img'); im.src = cover; im.alt = 'Imagem de ' + title; im.loading = 'lazy'; im.referrerPolicy = 'no-referrer'; cv.append(im); }
  else { cv.classList.add('ph'); cv.append(makeIcon([['path', {d: 'M12 21s7-6.2 7-11.5A7 7 0 0 0 5 9.5C5 14.8 12 21 12 21z'}], ['circle', {cx: 12, cy: 9.5, r: 2.5}]], 56)); }
  const main = el('div', 'pv-main');
  main.append(el('span', 'pv-cat', r.category || 'Estabelecimento no Google Maps'), el('h3', 'pv-title', title));
  const bd = el('div', 'pv-badges');
  if (r.review_rating) bd.append(el('span', 'pv-badge star', String(r.review_rating) + (r.review_count ? ' (' + r.review_count + ' avaliações)' : '')));
  if (r.status) bd.append(el('span', 'pv-badge', r.status));
  bd.append(el('span', 'pv-badge', ownSiteStatus(r.website)));
  main.append(bd);
  if (addr) main.append(el('p', 'pv-addr', addr));
  const ac = el('div', 'pv-actions');
  const mail = String(r.emails || '').split(/[,;\s]+/).find(m => /^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(m));
  if (mail) { const a = el('a', 'pv-btn', 'Enviar e-mail'); a.href = 'mailto:' + mail; ac.append(a); }
  if (isOwnSite(r.website)) ac.append(A(safeHref(r.website), 'Visitar site', 'pv-btn'));
  if (safeHref(r.link)) ac.append(A(safeHref(r.link), 'Abrir no Maps', 'pv-btn'));
  if (safeHref(r.reviews_link)) ac.append(A(safeHref(r.reviews_link), 'Avaliações no Google', 'pv-btn'));
  main.append(ac);
  hero.append(cv, main); root.append(hero);

  const gs = el('div', 'pv-gs'); root.append(gs);
  if (pics.length > 1) pvUnique(pics).then(list => {
    if (pvLast !== r) return;
    const ex = list.slice(1, 9);
    if (!ex.length) return;
    const g = el('div', 'pv-gallery' + (ex.length >= 3 ? ' many' : ''));
    ex.forEach((u, i) => {
      const a = A(u, '', ''), im = el('img');
      im.src = u; im.alt = title + ' — foto ' + (i + 2); im.loading = 'lazy'; im.referrerPolicy = 'no-referrer';
      a.append(im); g.append(a);
    });
    gs.replaceChildren(card('Mais fotos (' + ex.length + ')', g));
  });

  const grid = el('div', 'pv-grid'), left = el('div', 'pv-col'), right = el('div', 'pv-col');
  if (r.descriptions) left.append(card('Sobre o estabelecimento', el('p', '', r.descriptions)));
  const hv = hoursList(r.open_hours);
  if (!hv.length && r.open_hours) hv.push(String(r.open_hours));
  if (hv.length) {
    const H = el('div', 'pv-hours'), idx = new Date().getDay();
    const names = [['domingo', 'sunday'], ['segunda', 'monday'], ['terça', 'tuesday'], ['quarta', 'wednesday'], ['quinta', 'thursday'], ['sexta', 'friday'], ['sábado', 'saturday']][idx];
    hv.forEach(line => {
      const i = line.indexOf(': '), d = i > 0 ? line.slice(0, i) : '', t = i > 0 ? line.slice(i + 2) : line;
      const hr = el('div', 'pv-hr' + (d && names.some(n => d.toLowerCase().startsWith(n)) ? ' today' : ''));
      hr.append(el('span', '', d), el('b', '', t)); H.append(hr);
    });
    left.append(card('Horários', H));
  }
  const about = parseJsonValue(r.about, []);
  if (Array.isArray(about)) {
    const names = about.flatMap(g => (g.options || []).filter(o => o.enabled).map(o => o.name + (o.values && o.values.length ? ': ' + o.values.join(', ') : '')));
    if (names.length) { const c = el('div', 'pv-chips'); names.forEach(n => c.append(el('span', 'pv-chip', n))); left.append(card('Características', c)); }
  }
  const loc = [];
  if (addr) loc.push(row('Endereço', addr));
  if (r.latitude && r.longitude) loc.push(row('Coordenadas', r.latitude + ', ' + r.longitude));
  if (r.plus_code) loc.push(row('Plus Code', r.plus_code));
  if (r.timezone) loc.push(row('Fuso horário', r.timezone));
  if (r.owner) loc.push(row('Proprietário', r.owner));
  if (r.credit_cards_accepted) loc.push(row('Formas de pagamento', r.credit_cards_accepted));
  const lk = el('div', 'pv-links');
  [['Street View', r.street_view_url]].forEach(([t, u]) => { if (safeHref(u)) lk.append(A(safeHref(u), t, 'pv-btn')); });
  [['Cardápio', r.menu], ['Reservas', r.reservations], ['Pedido online', r.order_online]].forEach(([t, v]) => {
    readableLinks(v).filter(u => safeHref(u) && !isSocialUrl(u) && !isGoogleUrl(u)).slice(0, 1).forEach(u => lk.append(A(safeHref(u), t, 'pv-btn')));
  });
  if (lk.children.length) loc.push(lk);
  if (loc.length) left.append(card('Localização e links', ...loc));

  const ct = [row('Telefone', r.phone)];
  const mails = String(r.emails || '').split(/[,;\s]+/).filter(m => /^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(m));
  if (mails.length) {
    const w = el('div');
    mails.forEach(m => { const a = el('a', '', m); a.href = 'mailto:' + m; a.style.display = 'block'; w.append(a); });
    ct.push(row('E-mail', w));
  } else ct.push(row('E-mail', ''));
  if (isOwnSite(r.website)) {
    const w = el('div'); w.append(A(safeHref(r.website), String(r.website).replace(/^https?:\/\//i, ''))); ct.push(row('Site', w));
  } else ct.push(row('Site', ownSiteStatus(r.website)));
  right.append(card('Contato', ...ct));
  const nets = [['instagram', 'Instagram'], ['facebook', 'Facebook'], ['linkedin', 'LinkedIn'], ['tiktok', 'TikTok'], ['youtube', 'YouTube'], ['x', 'X / Twitter']], sg = el('div', 'pv-social');
  nets.forEach(([k, l]) => { const h = safeHref(String(r[k] || '').split(/[,\s]+/).find(Boolean) || ''); if (h) sg.append(A(h, l, 'pv-soc on')); else sg.append(el('span', 'pv-soc', l)); });
  right.append(card('Redes sociais', sg));
  const rc = [], dist = parseJsonValue(r.reviews_per_rating, null);
  if (dist && typeof dist === 'object') {
    const tot = Object.values(dist).reduce((s, c) => s + (Number(c) || 0), 0), w = el('div', 'pv-dist');
    Object.entries(dist).sort((a, b) => Number(b[0]) - Number(a[0])).forEach(([k, c]) => {
      const rw = el('div', 'pv-rate'), tr = el('div', 'pv-track'), f = el('div', 'pv-fill');
      f.style.width = (tot ? Math.round((Number(c) || 0) * 100 / tot) : 0) + '%';
      tr.append(f); rw.append(el('span', '', k + ' ★'), tr, el('span', '', String(c || 0))); w.append(rw);
    });
    rc.push(w);
  }
  const seen = new Set();
  L(r.user_reviews).concat(L(r.user_reviews_extended)).filter(v => v && typeof v === 'object').forEach(v => {
    const k = (v.Name || '') + '|' + (v.When || '') + '|' + (v.Description || '');
    if (seen.has(k) || seen.size >= 10) return; seen.add(k);
    const d = el('article', 'pv-rev'); d.append(el('strong', '', '★'.repeat(Math.min(5, Math.max(0, Number(v.Rating) || 0))) || 'Avaliação'));
    const who = [v.Name, v.When].filter(Boolean).join(' · ');
    if (who) d.append(el('small', '', who));
    d.append(el('span', '', v.Description || 'Sem comentário escrito.')); rc.push(d);
  });
  if (rc.length) right.append(card('Avaliações', ...rc));

  grid.append(left, right); root.append(grid);
  $('place-view').scrollTop = 0;
}

/* confirmação de exclusão sem .innerHTML */
function pvConfirm(title, text, okLabel) {
  return new Promise(res => {
    const mkE = (t, c, x) => { const e = document.createElement(t); if (c) e.className = c; if (x) e.textContent = x; return e; };
    const bg = mkE('div', 'cfm'), card = mkE('div', 'cfm-card'), ic = mkE('div', 'cfm-ic'), act = mkE('div', 'cfm-act');
    const no = mkE('button', '', 'Cancelar'), ok = mkE('button', 'cfm-ok', okLabel || 'Excluir');
    bg.setAttribute('role', 'alertdialog'); bg.setAttribute('aria-modal', 'true');
    ic.append(makeIcon([['path', {d: 'M3 6h18'}], ['path', {d: 'M19 6v14c0 1-1 2-2 2H7c-1 0-2-1-2-2V6'}], ['path', {d: 'M8 6V4c0-1 1-2 2-2h4c1 0 2 1 2 2v2'}], ['path', {d: 'M10 11v6'}], ['path', {d: 'M14 11v6'}]], 26));
    no.type = ok.type = 'button'; act.append(no, ok); card.append(ic, mkE('h2', '', title), mkE('p', '', text), act); bg.append(card); document.body.append(bg);
    const done = v => { document.removeEventListener('keydown', key, true); bg.remove(); res(v); };
    const key = e => { if (e.key === 'Escape') { e.stopImmediatePropagation(); e.preventDefault(); done(false); } };
    document.addEventListener('keydown', key, true);
    no.onclick = () => done(false); ok.onclick = () => done(true); bg.addEventListener('click', e => { if (e.target === bg) done(false); });
    no.focus();
  });
}
async function removeJob(j) {
  if (!(await pvConfirm('Excluir este job?', 'Os resultados temporários do job serão apagados. Leads já salvos na sua conta permanecem intactos.', 'Excluir'))) return;
  const r = await api('DELETE', '/api/v1/jobs/' + j.ID);
  say(r.ok ? 'Job excluído.' : 'Não foi possível excluir o job.', r.ok ? 'ok' : 'bad');
  if (openJobId === j.ID) closeJobModal();
  load();
}

/* barra de carregamento ondulada */
(function () {
  const P = 72, T = 1600, DIR = -1, LW = 5, AMP = 8, FAST = 35, MIN = 1.5, FOLLOW = 1.3, CATCH = 2.5;
  const last = new Map(), bars = new Set();
  const pctOf = p => Math.max(0, Math.min(100, (+p.value || 0) * 100 / (+p.max || 100)));
  function build(p, key) {
    const s = document.createElement('div'), c = document.createElement('canvas');
    s.className = 'snk'; c.setAttribute('aria-hidden', 'true'); s.append(c);
    s._c = c; s._p = p; s._key = key; s._shown = last.has(key) ? last.get(key) : 0; s._rate = 0; s._tp = null; s._tt = 0; s._rect = null;
    p.after(s); p._snk = s; bars.add(s); return s;
  }
  function draw(s, t) {
    const c = s._c, w = c.clientWidth, h = 30;
    if (!w) return;
    const dpr = window.devicePixelRatio || 1, W = Math.round(w * dpr), H = Math.round(h * dpr);
    if (c.width !== W || c.height !== H) { c.width = W; c.height = H; }
    const x = c.getContext('2d'); x.setTransform(dpr, 0, 0, dpr, 0, 0); x.clearRect(0, 0, w, h);
    const col = getComputedStyle(c).getPropertyValue('--accent').trim() || '#c9f53b';
    const x0 = LW / 2, x1 = x0 + (w - LW) * s._shown / 100, ph = (t % T) / T * P * -DIR;
    x.strokeStyle = col; x.lineWidth = LW; x.lineCap = 'round'; x.lineJoin = 'round'; x.beginPath();
    const y = u => 15 - AMP * Math.sin(2 * Math.PI * (u + ph) / P);
    x.moveTo(x0, y(x0));
    for (let u = x0 + 1; u < x1; u += 1) x.lineTo(u, y(u));
    x.lineTo(x1, y(x1)); x.stroke();
  }
  function walk(s, target, t, dt, fast) {
    if (s._tp !== null && target !== s._tp && t > s._tt) {
      const inst = (target - s._tp) / ((t - s._tt) / 1000);
      s._rate = s._rate ? s._rate * .6 + inst * .4 : inst;
    }
    if (s._tp === null || target !== s._tp) { s._tp = target; s._tt = t; }
    if (target < s._shown) { s._shown = target; s._rate = 0; return; }
    const d = target - s._shown;
    if (d <= 0) return;
    const v = fast ? Math.max(FAST, d / .6) : Math.max(MIN, Math.max(0, s._rate) * FOLLOW, d / CATCH);
    s._shown = Math.min(target, s._shown + v * dt);
  }
  function ghost(s) {
    const r = s._rect;
    if (!r) return false;
    s.classList.add('ghost'); s.style.left = (r.left + scrollX) + 'px'; s.style.top = (r.top + scrollY) + 'px';
    s.style.width = r.width + 'px'; s.style.height = r.height + 'px';
    document.body.append(s); s._ghost = true; return true;
  }
  function fade(s) { if (s._fade) return; s._fade = true; s.style.transition = 'opacity .35s'; s.style.opacity = '0'; setTimeout(() => { s.remove(); bars.delete(s); }, 450); }
  let prev = performance.now();
  function frame(t) {
    const dt = Math.min(.25, (t - prev) / 1000); prev = t;
    document.querySelectorAll('progress').forEach((p, i) => {
      const key = p.id || p.getAttribute('data-job') || ('#' + i), s = (p._snk && p._snk.isConnected) ? p._snk : build(p, key);
      walk(s, pctOf(p), t, dt); last.set(s._key, s._shown); draw(s, t);
      if (!s._ghost) { const r = s.getBoundingClientRect(); if (r.width) s._rect = {left: r.left, top: r.top, width: r.width, height: r.height}; }
    });
    bars.forEach(s => {
      if (!s.isConnected) {
        if (!s._ghost && s._shown < 99.5 && s._tp >= 90 && ghost(s)) {} else { bars.delete(s); return; }
      }
      if (s._p.isConnected && !s._ghost) return;
      walk(s, 100, t, dt, true); draw(s, t);
      if (s._shown >= 99.9) fade(s);
    });
    requestAnimationFrame(frame);
  }
  requestAnimationFrame(frame);
})();

(function () {
  const NAME = 'LeadMap';
  document.title = document.title.replace(/Radar( de Leads)?/i, NAME) || NAME;
  function nm() { document.querySelectorAll('.brand-name').forEach(e => { if (e.textContent !== NAME) e.textContent = NAME; }); }
  nm(); new MutationObserver(nm).observe(document.body, {childList: true, subtree: true, characterData: true});
})();

(function () {
  function small() {
    document.querySelectorAll('body *').forEach(e => {
      if (e.classList.contains('stx') || /^(BUTTON|A|LABEL|SCRIPT|STYLE|CANVAS|SVG)$/i.test(e.tagName)) return;
      for (const n of e.childNodes) if (n.nodeType === 3 && /^\s*Em execução/.test(n.textContent)) { e.classList.add('stx'); return; }
    });
  }
  let w = 0; new MutationObserver(() => { if (!w) w = requestAnimationFrame(() => { w = 0; small(); }); }).observe(document.body, {childList: true, subtree: true, characterData: true});
  small();
})();
"""


def patch(page):
    anchors = ('</style></head><body>\n<div class="shell">', '<div class="avatar" aria-hidden="true">RL</div>',
               '<footer class="foot">', '</script></body></html>')
    for a in anchors:
        if a not in page:
            logger.warning("ui_extra: anchor missing: %s", a)
            return page

    page = page.replace('</style></head><body>\n<div class="shell">',
                        _E(CSS) + '</style></head><body>\n<div class="shell">\n' + _E(AUTH), 1)
    page = page.replace('<div class="avatar" aria-hidden="true">RL</div>', _E(MENU), 1)
    page = page.replace('<footer class="foot">', _E(CONTA) + '<footer class="foot">', 1)
    page = page.replace('<div class="insight-muted">Meta do dia · <span id="jobs-goal-text">0 / 500</span></div>',
                        '<div class="insight-muted goal-meta-row">Meta do dia · <span id="jobs-goal-text">0 / 500</span></div>', 1)
    page = page.replace('<span class="brand-mark" aria-hidden="true">⌖</span>', BRAND, 1)
    page = page.replace('<h1 class="radar-title">', HERO + '<h1 class="radar-title">', 1)
    i = page.rfind('</script></body></html>')
    return page[:i] + _E(JS) + page[i:]
