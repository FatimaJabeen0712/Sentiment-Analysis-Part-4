"""Shared look for every page: petrol blue and ice white, with high-contrast text.

Colors (contrast ratios against their background are all at least 4.5:1, most above 7:1):
  petrol    #0B5D6E   buttons, accents, headings
  deep      #073B47   sidebar and hero background, dark text accents
  ice       #F3FAFC   page background
  ice-2     #E2F0F4   cards, tables, secondary background
  text      #0A2A33   body text on ice (about 14:1)
"""
from __future__ import annotations

import html

import plotly.io as pio
import streamlit as st

PETROL, DEEP, MID = "#0B5D6E", "#073B47", "#1B7F91"
ICE, ICE2, BORDER = "#F3FAFC", "#E2F0F4", "#BFD9E0"
TEXT, MUTED = "#0A2A33", "#3D5E69"
SENT_COLORS = {"positive": "#17806D", "neutral": "#8FA7AF", "negative": "#C0502F"}
COLORWAY = [PETROL, "#2AA3B5", "#8CCBD6", "#E0A03A", "#6B7F89", "#C0502F", "#17806D", "#073B47"]
PLOT_LAYOUT = dict(template="plotly_white", margin=dict(l=10, r=10, t=44, b=10), colorway=COLORWAY,
                   paper_bgcolor=ICE, plot_bgcolor="#FFFFFF",
                   font=dict(color=TEXT, size=13), title_font=dict(color=DEEP, size=16))

_t = pio.templates["plotly_white"]
_t.layout.colorway = COLORWAY
_t.layout.colorscale.sequential = [[0, "#E2F0F4"], [0.5, "#2AA3B5"], [1, "#073B47"]]
pio.templates.default = "plotly_white"

PAGES = [("pages/4_Publishing_Studio.py", "4", "Publish", "YouTube posting"),
         ("app.py", "1", "Listen", "Customer voice"),
         ("pages/2_Audience_Segments.py", "3", "Understand", "Audiences"),
         ("pages/1_Ad_Budget_Optimizer.py", "2", "Spend", "Ad budget"),
         ("pages/3_Project_Hub.py", "*", "Overview", "Action brief")]

CSS = f"""
<style>
:root {{ --petrol:{PETROL}; --deep:{DEEP}; --ice:{ICE}; --ice2:{ICE2}; --text:{TEXT}; --border:{BORDER}; }}
.stApp {{ background: var(--ice); color: var(--text); }}
.block-container, [data-testid="stMainBlockContainer"] {{ padding-top: 3.6rem !important; max-width: 1300px; }}
[data-testid="stSidebarNav"] {{ display: none; }}
[data-testid="stCaptionContainer"], [data-testid="stCaptionContainer"] p {{ opacity: 1 !important; }}
h1, h2, h3, h4 {{ color: var(--deep) !important; letter-spacing: -0.01em; }}
p, li, label, .stMarkdown, [data-testid="stCaptionContainer"] {{ color: var(--text); }}
[data-testid="stCaptionContainer"] p {{ color: #2F505B !important; }}
a {{ color: {PETROL}; font-weight: 600; }}

.pj-hero {{ border-bottom: 1px solid var(--border); padding: 0 0 .9rem 0; margin-bottom: 1.1rem; }}
.pj-hero h1 {{ font-family: Georgia, "Times New Roman", serif; font-weight: 600; color: {DEEP} !important;
  font-size: 2.1rem; line-height: 1.15; margin: 0 0 .3rem 0; padding: 0; }}
.pj-hero p {{ color: #2F505B !important; margin: 0; font-size: 1.02rem; max-width: 60rem; }}
.pj-hero .pj-tag {{ color:{PETROL}; font-size: .74rem; font-weight: 700; letter-spacing:.16em; margin-bottom: .35rem; }}
.pj-brand {{ font-family: Georgia, serif; font-size: 1.25rem; line-height: 1.2; color:#FFFFFF; padding: .2rem 0 .8rem 0; }}
.pj-brand span {{ font-family: sans-serif; font-size: .78rem; color:#BFE3EC; letter-spacing:.04em; }}
.pj-rule {{ border: 0; border-top: 1px solid rgba(255,255,255,.2); margin: .8rem 0; }}
[data-testid="stSidebar"] [data-testid="stPageLink"] a {{ border-radius: 8px; padding: .35rem .6rem; }}
[data-testid="stSidebar"] [data-testid="stPageLink"] a:hover {{ background: rgba(255,255,255,.12); }}
[data-testid="stSidebar"] [aria-current="page"] {{ background: rgba(255,255,255,.18) !important; }}
[data-testid="stSidebar"] .stButton > button {{ background: transparent; border: 1px solid #8FC3D0; }}
[data-testid="stSidebar"] .stButton > button p {{ color: #FFFFFF !important; }}
[data-testid="stSidebar"] .stButton > button:hover {{ background: rgba(255,255,255,.14); }}
.pj-kpis {{ display:flex; flex-wrap:wrap; background:#FFFFFF; border:1px solid var(--border); border-radius:12px; margin: .2rem 0 1.1rem 0; }}
.pj-kpi {{ flex:1 1 150px; padding:.75rem 1.1rem; border-right:1px solid var(--border); }}
.pj-kpi:last-child {{ border-right:0; }}
.pj-kpi span {{ display:block; font-size:.78rem; font-weight:600; letter-spacing:.06em; text-transform:uppercase; color:{MUTED}; }}
.pj-kpi b {{ display:block; font-family: Georgia, serif; font-size:1.7rem; font-weight:600; color:{DEEP}; line-height:1.25; }}
.pj-kpi em {{ font-style:normal; font-size:.82rem; color:{MUTED}; }}
.pj-section {{ margin: 1.1rem 0 .5rem 0; }}
.pj-section h3 {{ font-family: Georgia, serif; font-weight:600; font-size:1.3rem; margin:0; padding:0; }}
.pj-section p {{ margin:.15rem 0 0 0; color:{MUTED}; }}
.pj-note {{ padding:.55rem .85rem; border-radius:8px; background:{ICE2}; color:{TEXT}; margin:.4rem 0 .8rem 0; font-size:.95rem; }}
.pj-warn {{ background:#FFF4D6; color:#4A3500; border-left:4px solid #E0A03A; }}
.pj-good {{ background:#DDF2EC; color:#0B3D32; border-left:4px solid #17806D; }}
.pj-info {{ border-left:4px solid {PETROL}; }}
.pj-card {{ background:#FFFFFF; border:1px solid var(--border); border-radius:12px; padding:.8rem 1rem; margin:.35rem 0; }}
.pj-card-h {{ font-weight:700; color:{DEEP}; }}
.pj-card p {{ margin:.3rem 0 .2rem 0; color:{TEXT}; }}
.pj-card small {{ color:{MUTED}; }}
.pj-chip {{ display:inline-block; margin-left:.5rem; padding:.05rem .55rem; border-radius:999px; font-size:.74rem; font-weight:700; vertical-align:middle; }}
.pj-c-info {{ background:{ICE2}; color:{DEEP}; }} .pj-c-good {{ background:#DDF2EC; color:#0B3D32; }}
.pj-c-warn {{ background:#FFF1CC; color:#4A3500; }} .pj-c-bad {{ background:#FBE3DA; color:#6E2410; }}
.stTabs [data-baseweb="tab-list"] {{ border-bottom: 1px solid var(--border); }}

/* tabs */
.stTabs [data-baseweb="tab-list"] {{ gap: .25rem; border-bottom: 2px solid var(--border); }}
.stTabs [data-baseweb="tab"] {{ color: {MUTED}; font-weight: 600; padding: .55rem .9rem; background: transparent; }}
.stTabs [aria-selected="true"] {{ color: {PETROL} !important; }}
.stTabs [data-baseweb="tab-highlight"] {{ background-color: {PETROL}; height: 3px; }}

/* metric cards */
div[data-testid="stMetric"] {{ background: #FFFFFF; border: 1px solid var(--border);
  border-radius: 12px; padding: .65rem .85rem; }}
div[data-testid="stMetricLabel"] p {{ color: {MUTED} !important; font-weight: 600; }}
div[data-testid="stMetricValue"] {{ color: var(--deep) !important; }}
div[data-testid="stMetricValue"] > div {{ white-space: normal !important; overflow: visible !important; text-overflow: clip !important; font-size: 1.55rem; line-height: 1.25; }}

/* buttons */
.stButton > button, .stDownloadButton > button, .stFormSubmitButton > button {{ border-radius: 8px; font-weight: 600;
  border: 1.5px solid {PETROL}; color: {PETROL}; background: #FFFFFF; }}
.stButton > button:hover, .stDownloadButton > button:hover {{ background: {ICE2}; color: {DEEP}; border-color: {DEEP}; }}
.stButton > button[kind="primary"], .stFormSubmitButton > button[kind="primary"] {{ background: {PETROL}; color: #FFFFFF; border-color: {PETROL}; }}
.stButton > button[kind="primary"]:hover {{ background: {DEEP}; color: #FFFFFF; }}
.stButton > button[kind="primary"] p {{ color: #FFFFFF !important; }}

/* inputs */
.stTextInput input, .stTextArea textarea, .stNumberInput input, [data-baseweb="select"] > div,
[data-baseweb="input"] {{ background: #FFFFFF !important; color: {TEXT} !important; border-color: {BORDER} !important; }}
[data-baseweb="select"] span, [data-baseweb="select"] div {{ color: {TEXT}; }}
[data-baseweb="popover"] li, [data-baseweb="menu"] li {{ color: {TEXT} !important; background: #FFFFFF; }}
[data-baseweb="menu"] li:hover {{ background: {ICE2} !important; }}
::placeholder {{ color: #6A858E !important; opacity: 1 !important; }}

/* tables, expanders, alerts */
[data-testid="stDataFrame"] {{ border: 1px solid var(--border); border-radius: 8px; }}
[data-testid="stExpander"] {{ background: #FFFFFF; border: 1px solid var(--border); border-radius: 10px; }}
[data-testid="stExpander"] summary p {{ color: var(--deep) !important; font-weight: 600; }}
div[data-testid="stAlert"] {{ border-radius: 10px; border: 1px solid var(--border); border-left: 5px solid {PETROL}; }}
div[data-testid="stAlert"] p, div[data-testid="stAlert"] li {{ color: {TEXT} !important; }}
div[data-testid="stAlertContainer"] {{ background: #FFFFFF; }}
code {{ background: {ICE2}; color: {DEEP}; padding: .05rem .3rem; border-radius: 4px; }}

/* sidebar (deep petrol with ice text) */
[data-testid="stSidebar"] {{ background: {DEEP}; }}
[data-testid="stSidebar"] * {{ color: #EAF6F9; }}
[data-testid="stSidebar"] h1, [data-testid="stSidebar"] h2, [data-testid="stSidebar"] h3 {{ color: #FFFFFF !important; }}
[data-testid="stSidebar"] a {{ color: #FFFFFF; }}
[data-testid="stSidebar"] input, [data-testid="stSidebar"] textarea,
[data-testid="stSidebar"] [data-baseweb="select"] * {{ color: {TEXT} !important; }}
[data-testid="stSidebar"] [data-baseweb="select"] div, [data-testid="stSidebar"] [data-baseweb="input"],
[data-testid="stSidebar"] [data-baseweb="base-input"] {{ background-color: #FFFFFF !important; }}
[data-testid="stSidebar"] [data-baseweb="select"] svg {{ fill: {PETROL} !important; }}
[data-testid="stSidebar"] [data-testid="stSelectbox"] [data-baseweb="select"] div, [data-testid="stSidebar"] [data-testid="stMultiSelect"] [data-baseweb="select"] div {{ background-color: #FFFFFF !important; color: {TEXT} !important; }}
[data-testid="stSidebar"] :is([data-testid="stSelectbox"], [data-testid="stMultiSelect"]) div:has(input),
[data-testid="stSidebar"] :is([data-testid="stSelectbox"], [data-testid="stMultiSelect"]) div:has(input) * {{ background-color: #FFFFFF !important; color: {TEXT} !important; -webkit-text-fill-color: {TEXT} !important; }}
[data-testid="stSidebar"] :is([data-testid="stSelectbox"], [data-testid="stMultiSelect"]) svg {{ fill: {PETROL} !important; }}
[data-testid="stSidebar"] [data-baseweb="select"] > div, [data-testid="stSidebar"] [data-baseweb="select"] > div > div,
[data-testid="stSidebar"] [data-baseweb="select"] > div > div > div {{ background-color: #FFFFFF !important; color: {TEXT} !important; }}
[data-testid="stSidebar"] [data-baseweb="select"] input, [data-testid="stSidebar"] [data-baseweb="select"] span {{ color: {TEXT} !important; -webkit-text-fill-color: {TEXT} !important; }}
[data-testid="stSidebar"] [data-testid="stTooltipHoverTarget"], [data-testid="stSidebar"] [data-testid="stTooltipHoverTarget"] * {{ background: transparent !important; color: #EAF6F9 !important; fill: #EAF6F9 !important; }}
[data-testid="stSidebar"] [data-testid="stTooltipIcon"], [data-testid="stSidebar"] [data-testid="stTooltipIcon"] * {{ background: transparent !important; color: #EAF6F9 !important; fill: #EAF6F9 !important; }}
[data-testid="stSidebar"] [data-testid="stNumberInput"] button {{ background-color: {ICE2} !important; color: {DEEP} !important; }}
[data-testid="stSidebar"] [data-testid="stNumberInput"] button svg {{ fill: {DEEP} !important; }}
[data-testid="stSidebar"] [data-testid="stWidgetLabel"], [data-testid="stSidebar"] [data-testid="stWidgetLabel"] * {{ background: transparent !important; color: #EAF6F9 !important; }}
[data-testid="stSidebar"] [data-testid="stSelectbox"] svg, [data-testid="stSidebar"] [data-testid="stMultiSelect"] svg {{ fill: {PETROL} !important; }}
[data-testid="stSidebar"] [data-testid="stNumberInput"] button {{ background-color: {ICE2} !important; }}
[data-testid="stSidebar"] [data-testid="stRadio"] label p, [data-testid="stSidebar"] [data-testid="stCheckbox"] label p {{ color: #EAF6F9 !important; }}
[data-testid="stSidebar"] [data-testid="stCaptionContainer"] p {{ color: #D5EDF2 !important; }}
[data-testid="stSidebar"] [data-testid="stTooltipHoverTarget"] button, [data-testid="stSidebar"] [data-testid="stNumberInput"] [data-testid="stTooltipHoverTarget"] button {{ background-color: transparent !important; border: 0 !important; }}
[data-testid="stSidebar"] [data-testid="stTooltipHoverTarget"] button svg {{ fill: #EAF6F9 !important; }}
.pj-banner {{ background:#FFF4D6; color:#4A3500; border:1px solid #E5C56A; border-left:5px solid #E0A03A;
  border-radius:8px; padding:.55rem .9rem; font-weight:600; margin-bottom:.8rem; }}
.pj-flow {{ display:flex; gap:.6rem; flex-wrap:wrap; margin:.4rem 0 1rem 0; }}
.pj-step {{ flex:1 1 210px; background:#FFFFFF; border:1px solid {BORDER}; border-top:4px solid {PETROL}; border-radius:10px;
  padding:.7rem .9rem; color:{TEXT}; }}
.pj-step b {{ color:{DEEP}; }}
.pj-step span {{ color:{MUTED}; font-size:.86rem; }}
</style>
"""


def apply_theme(title: str, subtitle: str = "", tag: str = "", icon: str = "") -> None:
    """Inject the shared CSS and draw the page header. All text is escaped."""
    st.markdown(CSS, unsafe_allow_html=True)
    tag_html = f'<div class="pj-tag">{html.escape(tag)}</div>' if tag else ""
    st.markdown(f'<div class="pj-hero">{tag_html}<h1>{html.escape((icon + " " if icon else "") + title)}</h1>'
                f'<p>{html.escape(subtitle)}</p></div>', unsafe_allow_html=True)


def banner(text: str) -> None:
    st.markdown(f'<div class="pj-banner">{html.escape(text)}</div>', unsafe_allow_html=True)


def sidebar_nav() -> None:
    """Numbered links to every part (skipped silently if the page registry is unavailable, e.g. in tests)."""
    try:
        with st.sidebar:
            st.markdown('<div class="pj-brand">Customer Voice<br><span>for fashion &amp; jewelry brands</span></div>',
                        unsafe_allow_html=True)
            for path, num, name, hint in PAGES:
                st.page_link(path, label=f"{name}  \u00b7  {hint}", icon=None)
            st.markdown('<hr class="pj-rule">', unsafe_allow_html=True)
    except Exception:  # noqa: BLE001 - navigation is a convenience, never a reason to fail a page
        pass


def kpis(items) -> None:
    """A single quiet strip of figures: [(label, value, note), ...]. Replaces rows of boxed metrics."""
    cells = "".join(f'<div class="pj-kpi"><span>{html.escape(str(l))}</span><b>{html.escape(str(v))}</b>'
                    f'<em>{html.escape(str(n))}</em></div>' for l, v, n in items)
    st.markdown(f'<div class="pj-kpis">{cells}</div>', unsafe_allow_html=True)


def section(title: str, lead: str = "") -> None:
    """A section heading with one optional line of plain explanation."""
    lead_html = f'<p>{html.escape(lead)}</p>' if lead else ""
    st.markdown(f'<div class="pj-section"><h3>{html.escape(title)}</h3>{lead_html}</div>', unsafe_allow_html=True)


def note(text: str, kind: str = "info") -> None:
    """A quiet one-line note (kinds: info, warn, good)."""
    st.markdown(f'<div class="pj-note pj-{kind}">{html.escape(text)}</div>', unsafe_allow_html=True)


def chip(text: str, kind: str = "info") -> str:
    return f'<span class="pj-chip pj-c-{kind}">{html.escape(text)}</span>'


def card(title: str, body: str = "", chips: str = "", foot: str = "") -> None:
    """A content card. title/body/foot are escaped; chips must come from chip()."""
    st.markdown(f'<div class="pj-card"><div class="pj-card-h">{html.escape(title)}{chips}</div>'
                + (f'<p>{html.escape(body)}</p>' if body else "")
                + (f'<small>{html.escape(foot)}</small>' if foot else "") + '</div>', unsafe_allow_html=True)


def style_fig(fig):
    fig.update_layout(**PLOT_LAYOUT)
    fig.update_xaxes(tickfont=dict(color=TEXT), title_font=dict(color=TEXT), gridcolor="#D5E6EB")
    fig.update_yaxes(tickfont=dict(color=TEXT), title_font=dict(color=TEXT), gridcolor="#D5E6EB")
    fig.update_layout(legend=dict(font=dict(color=TEXT)))
    return fig


def plot_chart(fig, **_ignored) -> None:
    """Draw a Plotly figure in the project style (theme=None stops Streamlit recolouring it)."""
    st.plotly_chart(style_fig(fig), theme=None, width="stretch")
