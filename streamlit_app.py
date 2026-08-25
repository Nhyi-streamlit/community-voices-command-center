import os
from datetime import date, datetime, timedelta

import pandas as pd
import requests
import streamlit as st

st.set_page_config(
    page_title="Community Voices — Command Center",
    page_icon="❄️",
    layout="wide",
    initial_sidebar_state="collapsed",
)

# ── Constants ─────────────────────────────────────────────────────────────────

SPREADSHEET_ID = "1zQlOQYBqyVn9pAFjNQCM0LZleq1VktUmqFbuRq3Je8c"

Q3_TARGETS = {
    "speakers":       {"label": "Speakers Supported", "target": 25,  "unit": "speakers"},
    "events":         {"label": "3P Events",           "target": 20,  "unit": "events"},
    "partners":       {"label": "Partners",            "target": 4,   "unit": "partners"},
    "chapter_ints":   {"label": "Chapter Interests",   "target": 50,  "unit": "captured"},
    "satisfaction":   {"label": "Satisfaction Score",  "target": 4.0, "unit": "/ 5.0"},
    "meetups_confs":  {"label": "Meetups + Conf",      "target": 6,   "unit": "events"},
}

SNOWFLAKE_BLUE = "#29B5E8"

# ── Google Sheets auth & fetch ─────────────────────────────────────────────────

def _secrets():
    # Try st.secrets first (Streamlit Cloud / local secrets.toml)
    rt = ci = cs = sid = ""
    try:
        rt  = st.secrets["GOOGLE_REFRESH_TOKEN"]
        ci  = st.secrets["GOOGLE_CLIENT_ID"]
        cs  = st.secrets["GOOGLE_CLIENT_SECRET"]
        sid = st.secrets.get("GOOGLE_SPREADSHEET_ID",
              st.secrets.get("SPREADSHEET_ID", SPREADSHEET_ID))
    except Exception:
        pass
    # Fall back to env vars if any key is still missing
    if not rt:  rt  = os.environ.get("GOOGLE_REFRESH_TOKEN", "")
    if not ci:  ci  = os.environ.get("GOOGLE_CLIENT_ID", "")
    if not cs:  cs  = os.environ.get("GOOGLE_CLIENT_SECRET", "")
    if not sid: sid = os.environ.get("GOOGLE_SPREADSHEET_ID",
                      os.environ.get("SPREADSHEET_ID", SPREADSHEET_ID))
    return {"refresh_token": rt, "client_id": ci, "client_secret": cs, "spreadsheet_id": sid}


def _get_access_token(refresh_token: str, client_id: str, client_secret: str) -> str:
    resp = requests.post(
        "https://oauth2.googleapis.com/token",
        data={
            "client_id": client_id,
            "client_secret": client_secret,
            "refresh_token": refresh_token,
            "grant_type": "refresh_token",
        },
        timeout=10,
    )
    resp.raise_for_status()
    return resp.json()["access_token"]


def _read_range(range_name: str, spreadsheet_id: str, token: str) -> list[list]:
    url = (
        f"https://sheets.googleapis.com/v4/spreadsheets/{spreadsheet_id}"
        f"/values/{requests.utils.quote(range_name)}"
    )
    resp = requests.get(url, headers={"Authorization": f"Bearer {token}"}, timeout=15)
    resp.raise_for_status()
    return resp.json().get("values", [])


def _rows_to_df(rows: list[list]) -> pd.DataFrame:
    if not rows or len(rows) < 2:
        return pd.DataFrame()
    headers = rows[0]
    data = rows[1:]
    # Pad short rows
    data = [r + [""] * (len(headers) - len(r)) for r in data]
    return pd.DataFrame(data, columns=headers)


@st.cache_data(ttl=300)
def load_all_data() -> dict:
    s = _secrets()
    if not all([s["refresh_token"], s["client_id"], s["client_secret"]]):
        return {"error": "Google credentials not configured. Add them to .streamlit/secrets.toml."}

    try:
        token = _get_access_token(s["refresh_token"], s["client_id"], s["client_secret"])
        sid = s["spreadsheet_id"]

        forms_rows    = _read_range("Filled Form!A1:V80",          sid, token)
        schedule_rows = _read_range("Global Event Schedule!A4:T80", sid, token)
        budget_rows   = _read_range("Budget Tracker!A1:H20",        sid, token)
        feedback_rows = _read_range("Talk Feedback!A1:Z200",        sid, token)

        return {
            "forms":    _rows_to_df(forms_rows),
            "schedule": _rows_to_df(schedule_rows),
            "budget":   budget_rows,
            "feedback": _rows_to_df(feedback_rows),
            "error":    None,
        }
    except Exception as exc:
        import traceback
        return {"error": f"{exc}\n{traceback.format_exc()}"}


# ── Date helpers ───────────────────────────────────────────────────────────────

def _parse_date(val: str) -> date | None:
    if not val or not str(val).strip():
        return None
    for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%m/%d", "%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%dT%H:%M:%S"):
        try:
            d = datetime.strptime(str(val).strip(), fmt)
            if d.year == 1900:  # strptime default year for %m/%d
                d = d.replace(year=date.today().year)
            return d.date()
        except ValueError:
            continue
    return None


def _parse_datetime(val: str) -> datetime | None:
    if not val or not str(val).strip():
        return None
    for fmt in ("%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(str(val).strip(), fmt)
        except ValueError:
            continue
    return None


# ── Schedule parsing helpers ───────────────────────────────────────────────────

def _split_schedule(df: pd.DataFrame):
    """Return (main_schedule, submitted_events, available_speakers) as DataFrames."""
    if df.empty:
        return pd.DataFrame(), pd.DataFrame(), pd.DataFrame()

    # Find separator rows by looking for rows whose first non-empty cell contains "ADDITIONAL"
    sep1 = sep2 = None
    for i, row in df.iterrows():
        first = str(row.iloc[0]).strip()
        if "ADDITIONAL SPEAKER" in first.upper():
            sep1 = i
        if "REMAINING AVAILABLE" in first.upper():
            sep2 = i

    if sep1 is None:
        return df, pd.DataFrame(), pd.DataFrame()

    main = df.iloc[:sep1].copy()
    main = main[main.iloc[:, 0].str.strip().ne("") & main.iloc[:, 0].str.strip().ne("Date")]

    if sep2 is None:
        submitted = df.iloc[sep1 + 1:].copy()
        available = pd.DataFrame()
    else:
        submitted = df.iloc[sep1 + 1:sep2].copy()
        available = df.iloc[sep2 + 1:].copy()

    # Drop header-repeat rows and blanks
    submitted = submitted[submitted.iloc[:, 0].str.strip().ne("") &
                          submitted.iloc[:, 0].str.strip().ne("Date")]
    available = available[available.iloc[:, 0].str.strip().ne("") &
                          available.iloc[:, 0].str.strip().ne("Speaker")]

    return main, submitted, available


# ── To-do derivation ───────────────────────────────────────────────────────────

def derive_todos(forms: pd.DataFrame, schedule: pd.DataFrame, today: date) -> dict:
    urgent, today_items, this_week = [], [], []

    main_sched, submitted_events, available_spkrs = _split_schedule(schedule)

    # Speakers already on the schedule (for dedup)
    scheduled_emails = set()
    if not main_sched.empty and "Email" in main_sched.columns:
        scheduled_emails = set(main_sched["Email"].str.lower().str.strip().tolist())

    # ── URGENT: departure within 7 days with no confirmed travel ──────────────
    if not forms.empty and "Departure Date" in forms.columns:
        for _, row in forms.iterrows():
            if str(row.get("Submission ID", "")).strip() == "VERIFY-ID":
                continue
            dep = _parse_date(str(row.get("Departure Date", "")))
            if dep and today <= dep <= today + timedelta(days=7):
                name = f"{row.get('First Name', '')} {row.get('Last Name', '')}".strip()
                dest = str(row.get("Traveling To", "")).strip() or "destination TBD"
                cost = str(row.get("Traveling From", "")).strip()  # col is mislabeled in sheet
                event = str(row.get("Event Name", "")).strip() or "event TBD"
                urgent.append(
                    f"**Book travel for {name}** — departs {dep.strftime('%b %d')} "
                    f"to {dest} for {event}. "
                    f"Est. ${str(row.get('Traveling To', '')).strip() or '?'}"
                )

    # ── URGENT: events in next 2 days on main schedule ────────────────────────
    if not main_sched.empty:
        date_col = main_sched.columns[0]
        speaker_col = "Speaker" if "Speaker" in main_sched.columns else main_sched.columns[4]
        city_col = "City" if "City" in main_sched.columns else main_sched.columns[2]
        content_col = "Content Title" if "Content Title" in main_sched.columns else None
        status_col = "Status" if "Status" in main_sched.columns else None

        for _, row in main_sched.iterrows():
            ev_date = _parse_date(str(row.get(date_col, "")))
            if ev_date and 0 <= (ev_date - today).days <= 2:
                speaker = str(row.get(speaker_col, "")).strip()
                city = str(row.get(city_col, "")).strip()
                content = str(row.get(content_col, "")).strip() if content_col else ""
                note = "no content title on file" if not content else "content on file"
                urgent.append(
                    f"**Confirm {speaker} is set for {ev_date.strftime('%b %d')} in {city}** "
                    f"— {note}"
                )

    # ── TODAY: new form submissions (last 7 days) not yet on schedule ─────────
    if not forms.empty and "Submitted At" in forms.columns:
        cutoff = today - timedelta(days=7)
        for _, row in forms.iterrows():
            sid_val = str(row.get("Submission ID", "")).strip()
            if sid_val == "VERIFY-ID":
                continue
            submitted_at = _parse_datetime(str(row.get("Submitted At", "")))
            if not submitted_at:
                continue
            if submitted_at.date() < cutoff:
                continue
            email = str(row.get("Email", "")).lower().strip()
            # Skip if already on schedule (they're a logistics request, not new intake)
            if email in scheduled_emails:
                # Still show as logistics request if they have a departure date
                dep = _parse_date(str(row.get("Departure Date", "")))
                if dep and dep > today:
                    name = f"{row.get('First Name', '')} {row.get('Last Name', '')}".strip()
                    event = str(row.get("Event Name", "")).strip() or "their event"
                    support = str(row.get("Departure Date", "")).strip()
                    today_items.append(
                        f"**Process logistics for {name}** — travel request for {event}, "
                        f"departs {dep.strftime('%b %d') if dep else 'TBD'}"
                    )
                continue
            name = f"{row.get('First Name', '')} {row.get('Last Name', '')}".strip()
            country = str(row.get("Country", "")).strip()
            event = str(row.get("Event Name", "")).strip() or "seeking a stage"
            community = str(row.get("Community", "")).strip()
            today_items.append(
                f"**Review + respond to {name}'s application** — {community}, "
                f"{country}, {event}"
            )

    # ── TODAY: welcome emails not sent ────────────────────────────────────────
    if not main_sched.empty and "Welcome Email" in main_sched.columns:
        date_col = main_sched.columns[0]
        speaker_col = "Speaker" if "Speaker" in main_sched.columns else main_sched.columns[4]
        city_col = "City" if "City" in main_sched.columns else main_sched.columns[2]
        for _, row in main_sched.iterrows():
            welcome = str(row.get("Welcome Email", "")).strip().lower()
            if welcome not in ("sent", "yes"):
                speaker = str(row.get(speaker_col, "")).strip()
                city = str(row.get(city_col, "")).strip()
                ev_date = str(row.get(date_col, "")).strip()
                if speaker:
                    today_items.append(
                        f"**Send welcome email to {speaker}** — {ev_date} {city}"
                    )

    # ── TODAY: missing content titles for events within 14 days ──────────────
    if not main_sched.empty and "Content Title" in main_sched.columns:
        date_col = main_sched.columns[0]
        speaker_col = "Speaker" if "Speaker" in main_sched.columns else main_sched.columns[4]
        city_col = "City" if "City" in main_sched.columns else main_sched.columns[2]
        for _, row in main_sched.iterrows():
            ev_date = _parse_date(str(row.get(date_col, "")))
            if ev_date and 0 <= (ev_date - today).days <= 14:
                content = str(row.get("Content Title", "")).strip()
                if not content:
                    speaker = str(row.get(speaker_col, "")).strip()
                    city = str(row.get(city_col, "")).strip()
                    today_items.append(
                        f"**Chase content title from {speaker}** — event "
                        f"{ev_date.strftime('%b %d')} {city} (title due 2 wks before)"
                    )

    # ── THIS WEEK: pending RSVPs ───────────────────────────────────────────────
    if not main_sched.empty and "Status" in main_sched.columns:
        date_col = main_sched.columns[0]
        speaker_col = "Speaker" if "Speaker" in main_sched.columns else main_sched.columns[4]
        for _, row in main_sched.iterrows():
            if str(row.get("Status", "")).strip().lower() == "pending rsvp":
                speaker = str(row.get(speaker_col, "")).strip()
                ev_date = str(row.get(date_col, "")).strip()
                this_week.append(
                    f"**Chase RSVP from {speaker}** — event {ev_date}, still 'Pending RSVP'"
                )

    # ── THIS WEEK: unassigned speakers with opening Sep/Oct window ────────────
    if not available_spkrs.empty:
        spkr_col = available_spkrs.columns[0]
        city_col = available_spkrs.columns[1] if len(available_spkrs.columns) > 1 else None
        timing_col = available_spkrs.columns[3] if len(available_spkrs.columns) > 3 else None
        topics_col = available_spkrs.columns[4] if len(available_spkrs.columns) > 4 else None
        for _, row in available_spkrs.iterrows():
            name = str(row.get(spkr_col, "")).strip()
            if not name:
                continue
            timing = str(row.get(timing_col, "")).strip() if timing_col else ""
            topics = str(row.get(topics_col, "")).strip() if topics_col else ""
            city = str(row.get(city_col, "")).strip() if city_col else ""
            if "sep" in timing.lower() or "oct" in timing.lower():
                this_week.append(
                    f"**Match {name} to an open slot** — {city}, prefers {timing}, {topics}"
                )

    return {"urgent": urgent, "today": today_items, "this_week": this_week}


# ── Budget parsing ─────────────────────────────────────────────────────────────

def parse_budget(budget_rows: list) -> dict:
    defaults = {"total": 100_000, "committed": 0, "disbursed": 0, "remaining": 100_000, "pct": 0.0}
    try:
        for row in budget_rows:
            if row and str(row[0]).strip() == "Total Budget (USD)":
                idx = budget_rows.index(row)
                vals = budget_rows[idx + 1] if idx + 1 < len(budget_rows) else []
                if vals:
                    total     = float(str(vals[0]).replace(",", "") or 100_000)
                    committed = float(str(vals[1]).replace(",", "") or 0) if len(vals) > 1 else 0
                    disbursed = float(str(vals[2]).replace(",", "") or 0) if len(vals) > 2 else 0
                    remaining = total - disbursed
                    pct       = disbursed / total if total else 0
                    return {"total": total, "committed": committed,
                            "disbursed": disbursed, "remaining": remaining, "pct": pct}
    except Exception:
        pass
    return defaults


# ── Q3 actuals derivation ─────────────────────────────────────────────────────

def derive_q3_actuals(
    main_sched: pd.DataFrame,
    submitted_events: pd.DataFrame,
    feedback: pd.DataFrame,
    chapter_interests_manual: int,
) -> dict:
    speakers = 0
    partners = set()
    meetups_confs = 0

    if not main_sched.empty:
        speaker_col = "Speaker" if "Speaker" in main_sched.columns else main_sched.columns[4]
        partner_col = "Partner" if "Partner" in main_sched.columns else None
        format_col  = "Format" if "Format" in main_sched.columns else None

        speakers = main_sched[speaker_col].str.strip().ne("").sum()

        if partner_col:
            for p in main_sched[partner_col].dropna():
                for part in str(p).split("/"):
                    part = part.strip()
                    if part and part.upper() not in ("SNOWFLAKE", ""):
                        partners.add(part)

        if format_col:
            for fmt in main_sched[format_col].dropna():
                if any(k in str(fmt).lower() for k in ("meetup", "conference", "conf")):
                    meetups_confs += 1

    # Events = main schedule + submitted events
    events = int(speakers)  # one speaker per event in main schedule
    if not submitted_events.empty:
        events += len(submitted_events[submitted_events.iloc[:, 0].str.strip().ne("")])

    # Satisfaction score from Talk Feedback
    satisfaction = 0.0
    if not feedback.empty:
        score_candidates = [c for c in feedback.columns if "score" in c.lower() or "rating" in c.lower()]
        if score_candidates:
            scores = pd.to_numeric(feedback[score_candidates[0]], errors="coerce").dropna()
            satisfaction = round(scores.mean(), 1) if not scores.empty else 0.0

    return {
        "speakers":      int(speakers),
        "events":        events,
        "partners":      len(partners),
        "chapter_ints":  chapter_interests_manual,
        "satisfaction":  satisfaction,
        "meetups_confs": meetups_confs,
    }


# ── Styling helpers ────────────────────────────────────────────────────────────

def _progress_color(actual, target) -> str:
    if target == 0:
        return "#29B5E8"
    ratio = actual / target
    if ratio >= 1.0:
        return "#00C170"   # green — hit
    if ratio >= 0.7:
        return "#FFB300"   # amber — on track
    return "#FF4B4B"       # red — behind


def _pct_bar(actual, target, color: str) -> str:
    pct = min(actual / target, 1.0) * 100 if target else 0
    return f"""
    <div style="background:#e0e0e0;border-radius:4px;height:8px;margin-top:6px;">
      <div style="background:{color};width:{pct:.0f}%;height:8px;border-radius:4px;"></div>
    </div>"""


def _goal_card(label: str, actual, target, unit: str) -> str:
    color = _progress_color(actual, target)
    bar = _pct_bar(actual, target, color)
    pct_label = f"{actual / target * 100:.0f}%" if target else "—"
    actual_fmt = f"{actual:.1f}" if isinstance(actual, float) else str(actual)
    return f"""
    <div style="background:#1a1a2e;border:1px solid #2a2a4a;border-radius:10px;
                padding:16px 20px;height:110px;">
      <div style="font-size:0.72rem;color:#9ba3b8;text-transform:uppercase;
                  letter-spacing:0.06em;margin-bottom:4px;">{label}</div>
      <div style="font-size:1.6rem;font-weight:700;color:{color};">{actual_fmt}
        <span style="font-size:0.85rem;color:#9ba3b8;font-weight:400;">
          / {target} {unit}
        </span>
      </div>
      <div style="font-size:0.72rem;color:#9ba3b8;margin-top:2px;">{pct_label} to target</div>
      {bar}
    </div>"""


def _todo_item(n: int, text: str, priority: str) -> str:
    colors = {"urgent": "#FF4B4B", "today": "#FFB300", "week": "#29B5E8"}
    dot_color = colors.get(priority, "#29B5E8")
    return f"""
    <div style="display:flex;align-items:flex-start;gap:10px;padding:10px 0;
                border-bottom:1px solid #1e1e2e;">
      <span style="background:{dot_color};color:white;border-radius:50%;
                   min-width:22px;height:22px;display:flex;align-items:center;
                   justify-content:center;font-size:0.72rem;font-weight:700;
                   margin-top:1px;">{n}</span>
      <span style="font-size:0.88rem;line-height:1.4;color:#d0d6e8;">{text}</span>
    </div>"""


# ── Main app ───────────────────────────────────────────────────────────────────

def main():
    today = date.today()
    now_str = today.strftime("%A, %B %-d, %Y")

    # Global styles
    st.markdown("""
    <style>
      @import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&display=swap');
      html, body, [class*="st-"], button, label, p, h1, h2, h3, span, div {
        font-family: 'Inter', sans-serif !important;
      }
      section[data-testid="stSidebar"] { display: none; }
      [data-testid="collapsedControl"]  { display: none; }
      .stApp { background: #0e0e1a; }
      h1, h2, h3 { color: #e8eaf0 !important; }
    </style>
    """, unsafe_allow_html=True)

    # ── Header ────────────────────────────────────────────────────────────────
    st.markdown(f"""
    <div style="background:linear-gradient(135deg,#1a2744 0%,#0e1a35 100%);
                border:1px solid #29B5E8;border-radius:14px;
                padding:28px 36px;margin-bottom:28px;">
      <div style="font-size:0.75rem;color:#7ED8F6;text-transform:uppercase;
                  letter-spacing:0.1em;margin-bottom:6px;">
        ❄ SNOWFLAKE COMMUNITY VOICES
      </div>
      <h1 style="margin:0 0 4px 0;font-size:1.9rem;color:#ffffff !important;">
        Good Morning, Aba
      </h1>
      <div style="color:#9ba3b8;font-size:0.92rem;">{now_str}</div>
    </div>
    """, unsafe_allow_html=True)

    # ── Load data ─────────────────────────────────────────────────────────────
    with st.spinner("Loading live data from working sheet..."):
        data = load_all_data()

    if data.get("error"):
        st.error(f"Could not load sheet data: {data['error']}")
        st.info("Add Google credentials to `.streamlit/secrets.toml` — see `secrets.toml.template`.")
        st.stop()

    forms    = data["forms"]
    schedule = data["schedule"]
    budget   = parse_budget(data["budget"])
    feedback = data["feedback"]

    main_sched, submitted_events, available_spkrs = _split_schedule(schedule)

    # ── Manual chapter interests input (sidebar-style inline) ────────────────
    col_ci, _ = st.columns([1, 4])
    with col_ci:
        chapter_interests = st.number_input(
            "Chapter interests captured (manual)",
            min_value=0, max_value=500, value=0, step=1,
            help="Enter the current count of World Tour chapter interests captured — "
                 "update this daily until it's tracked in the sheet.",
        )

    # ── Q3 Goals ──────────────────────────────────────────────────────────────
    actuals = derive_q3_actuals(main_sched, submitted_events, feedback, chapter_interests)

    st.markdown("### Q3 Goals")
    g_cols = st.columns(6)
    goal_keys = list(Q3_TARGETS.keys())
    for i, key in enumerate(goal_keys):
        meta   = Q3_TARGETS[key]
        actual = actuals[key]
        target = meta["target"]
        with g_cols[i]:
            st.markdown(_goal_card(meta["label"], actual, target, meta["unit"]),
                        unsafe_allow_html=True)

    # Overall Q3 health
    scored_goals = [(actuals[k], Q3_TARGETS[k]["target"]) for k in goal_keys
                    if Q3_TARGETS[k]["target"] > 0 and isinstance(actuals[k], (int, float))]
    overall_pct = (
        sum(min(a / t, 1.0) for a, t in scored_goals) / len(scored_goals) * 100
        if scored_goals else 0
    )
    health_color = "#00C170" if overall_pct >= 90 else "#FFB300" if overall_pct >= 60 else "#FF4B4B"
    st.markdown(
        f'<div style="text-align:right;font-size:0.8rem;color:{health_color};'
        f'margin-top:6px;">Q3 overall: {overall_pct:.0f}% to targets</div>',
        unsafe_allow_html=True,
    )

    st.divider()

    # ── To-do list ────────────────────────────────────────────────────────────
    todos = derive_todos(forms, schedule, today)
    urgent_items  = todos["urgent"]
    today_items   = todos["today"]
    thisweek_items = todos["this_week"]
    total_todos = len(urgent_items) + len(today_items) + len(thisweek_items)

    st.markdown(f"### Your {total_todos} to-dos for today")

    left_col, right_col = st.columns(2)

    with left_col:
        if urgent_items:
            st.markdown(
                '<div style="font-size:0.78rem;font-weight:700;color:#FF4B4B;'
                'text-transform:uppercase;letter-spacing:0.08em;margin-bottom:4px;">'
                f"🔴 URGENT ({len(urgent_items)})</div>",
                unsafe_allow_html=True,
            )
            html = ""
            for i, item in enumerate(urgent_items, 1):
                html += _todo_item(i, item, "urgent")
            st.markdown(html, unsafe_allow_html=True)
        else:
            st.markdown(
                '<div style="color:#00C170;font-size:0.88rem;padding:12px 0;">'
                '✓ No urgent items</div>',
                unsafe_allow_html=True,
            )

    with right_col:
        offset = len(urgent_items) + 1
        if today_items:
            st.markdown(
                '<div style="font-size:0.78rem;font-weight:700;color:#FFB300;'
                'text-transform:uppercase;letter-spacing:0.08em;margin-bottom:4px;">'
                f"🟡 TODAY ({len(today_items)})</div>",
                unsafe_allow_html=True,
            )
            html = ""
            for i, item in enumerate(today_items, offset):
                html += _todo_item(i, item, "today")
            st.markdown(html, unsafe_allow_html=True)

        if thisweek_items:
            wk_offset = offset + len(today_items)
            st.markdown(
                '<div style="font-size:0.78rem;font-weight:700;color:#29B5E8;'
                'text-transform:uppercase;letter-spacing:0.08em;'
                'margin-top:18px;margin-bottom:4px;">'
                f"🔵 THIS WEEK ({len(thisweek_items)})</div>",
                unsafe_allow_html=True,
            )
            html = ""
            for i, item in enumerate(thisweek_items, wk_offset):
                html += _todo_item(i, item, "week")
            st.markdown(html, unsafe_allow_html=True)

    st.divider()

    # ── Pipeline snapshot ─────────────────────────────────────────────────────
    st.markdown("### Pipeline Snapshot")
    p1, p2, p3, p4 = st.columns(4)

    # Next 14 days
    with p1:
        st.markdown("**Events · Next 14 Days**")
        upcoming = []
        if not main_sched.empty:
            date_col    = main_sched.columns[0]
            speaker_col = "Speaker" if "Speaker" in main_sched.columns else main_sched.columns[4]
            city_col    = "City"    if "City"    in main_sched.columns else main_sched.columns[2]
            status_col  = "Status"  if "Status"  in main_sched.columns else None
            partner_col = "Partner" if "Partner" in main_sched.columns else None
            for _, row in main_sched.iterrows():
                ev = _parse_date(str(row.get(date_col, "")))
                if ev and 0 <= (ev - today).days <= 14:
                    speaker = str(row.get(speaker_col, "")).strip()
                    city    = str(row.get(city_col, "")).strip()
                    status  = str(row.get(status_col, "")).strip() if status_col else ""
                    partner = str(row.get(partner_col, "")).strip() if partner_col else ""
                    upcoming.append({
                        "Date": ev.strftime("%b %d"), "Speaker": speaker,
                        "City": city, "Status": status,
                    })
        if upcoming:
            st.dataframe(pd.DataFrame(upcoming), hide_index=True, use_container_width=True)
        else:
            st.caption("No events in the next 14 days")

    # New applications
    with p2:
        st.markdown("**New Applications · Last 7 Days**")
        new_apps = []
        if not forms.empty and "Submitted At" in forms.columns:
            cutoff = today - timedelta(days=7)
            for _, row in forms.iterrows():
                if str(row.get("Submission ID", "")).strip() == "VERIFY-ID":
                    continue
                dt = _parse_datetime(str(row.get("Submitted At", "")))
                if dt and dt.date() >= cutoff:
                    name = f"{row.get('First Name', '')} {row.get('Last Name', '')}".strip()
                    new_apps.append({
                        "Name": name,
                        "Community": str(row.get("Community", "")).strip()[:20],
                        "Country": str(row.get("Country", "")).strip(),
                    })
        if new_apps:
            st.dataframe(pd.DataFrame(new_apps), hide_index=True, use_container_width=True)
        else:
            st.caption("No new applications in the last 7 days")

    # Unassigned speakers
    with p3:
        st.markdown("**Available Speakers · Unassigned**")
        if not available_spkrs.empty:
            spkr_col   = available_spkrs.columns[0]
            city_col2  = available_spkrs.columns[1] if len(available_spkrs.columns) > 1 else None
            timing_col = available_spkrs.columns[3] if len(available_spkrs.columns) > 3 else None
            pool = []
            for _, row in available_spkrs.iterrows():
                name = str(row.get(spkr_col, "")).strip()
                if not name:
                    continue
                pool.append({
                    "Speaker": name,
                    "City": str(row.get(city_col2, "")).strip() if city_col2 else "",
                    "Timing": str(row.get(timing_col, "")).strip() if timing_col else "",
                })
            if pool:
                st.dataframe(pd.DataFrame(pool), hide_index=True, use_container_width=True)
            else:
                st.caption("No unassigned speakers")
        else:
            st.caption("No unassigned speakers")

    # Budget
    with p4:
        st.markdown("**Budget**")
        pct_used = budget["pct"] * 100
        bud_color = "#00C170" if pct_used < 70 else "#FFB300" if pct_used < 85 else "#FF4B4B"
        st.markdown(
            f'<div style="font-size:1.6rem;font-weight:700;color:{bud_color};">'
            f'${budget["remaining"]:,.0f}</div>'
            f'<div style="font-size:0.78rem;color:#9ba3b8;">remaining of '
            f'${budget["total"]:,.0f} ({pct_used:.0f}% used)</div>'
            f'<div style="font-size:0.78rem;color:#9ba3b8;margin-top:4px;">'
            f'Disbursed: ${budget["disbursed"]:,.0f}</div>'
            f'{_pct_bar(budget["disbursed"], budget["total"], bud_color)}',
            unsafe_allow_html=True,
        )
        if pct_used >= 80:
            st.warning(f"⚠️ Budget is {pct_used:.0f}% used — review remaining commitments.")

    # ── Footer ────────────────────────────────────────────────────────────────
    st.markdown(
        '<div style="text-align:center;color:#4a5068;font-size:0.72rem;'
        'margin-top:32px;padding-top:16px;border-top:1px solid #1e1e2e;">'
        "Community Voices Command Center · Snowflake · data refreshes every 5 min · "
        '<a href="https://docs.google.com/spreadsheets/d/1zQlOQYBqyVn9pAFjNQCM0LZleq1VktUmqFbuRq3Je8c" '
        'target="_blank" style="color:#29B5E8;">Open Working Sheet ↗</a>'
        "</div>",
        unsafe_allow_html=True,
    )

    # ── Refresh button ────────────────────────────────────────────────────────
    if st.button("↺ Refresh data"):
        st.cache_data.clear()
        st.rerun()


if __name__ == "__main__":
    main()
