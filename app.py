import os, io, re, json, difflib, pickle
from typing import Optional, Dict, List
from flask import Flask, render_template, request, send_file, jsonify, redirect, url_for, flash
import pandas as pd
import numpy as np
from joblib import load as jload
from werkzeug.security import generate_password_hash, check_password_hash
from email_validator import validate_email, EmailNotValidError
from pymongo import MongoClient, ASCENDING, errors as mongo_errors
from flask import session, g
import datetime as dt
import uuid
import re
from functools import wraps




# =========================================================
# Settings
# =========================================================
MODEL_DIR = os.environ.get("MODEL_DIR", "models")
DATA_DIR  = os.environ.get("DATA_DIR",  "data")

LOW_FILE  = os.environ.get("LOW_FILE",  "low end 700 range.csv")
MID_FILE  = os.environ.get("MID_FILE",  "mid range pc build.xlsx")
HIGH_FILE = os.environ.get("HIGH_FILE", "high end pc builds.csv")

# Objective 1 model (tier classifier)
MODEL_PKL = os.path.join(MODEL_DIR, "tier_pipeline.pkl")
MODEL_JB  = os.path.join(MODEL_DIR, "tier_pipeline.joblib")

# Objectives 2 & 3 unified bundle
RECOM_PKL = os.path.join(MODEL_DIR, "pcbuild_system.pkl")

# Gemini key (optional). Put it in .env as GEMINI_API_KEY=xxxxx
# (No hardcoded key for safety)
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "AIzaSyCTFruDXJGe1UyRZzkQ8pzSmgwnmRDPecg")

# =========================================================
# Flask app
# =========================================================
def login_required(f):
    @wraps(f)
    def _wrap(*args, **kwargs):
        if not g.user:
            flash("Please login to continue.", "warning")
            return redirect(url_for("login_get"))
        return f(*args, **kwargs)
    return _wrap
app = Flask(__name__)

# =========================================================
# Load Objective 1 pipeline
# =========================================================
def load_pipeline() -> object:
    if os.path.exists(MODEL_PKL):
        with open(MODEL_PKL, "rb") as f:
            pipe = pickle.load(f)
        print(f"[MODEL] Loaded: {MODEL_PKL}")
        return pipe
    if os.path.exists(MODEL_JB):
        pipe = jload(MODEL_JB)
        print(f"[MODEL] Loaded: {MODEL_JB}")
        return pipe
    raise FileNotFoundError("No model found (tier_pipeline.pkl or tier_pipeline.joblib).")

PIPE = load_pipeline()
# -------------------- Auth / DB setup --------------------
app.secret_key = os.environ.get("SECRET_KEY", "dev-key-change-me")

MONGO_URI = os.environ.get("MONGO_URI", "mongodb://localhost:27017")
MONGO_DB  = os.environ.get("MONGO_DB",  "pcbuild")

_mclient = MongoClient(MONGO_URI)
mdb = _mclient[MONGO_DB]
users = mdb["users"]

# Helpful indexes (unique email & mobile)
try:
    users.create_index([("email", ASCENDING)], unique=True, name="uniq_email")
    users.create_index([("mobile", ASCENDING)], unique=True, sparse=True, name="uniq_mobile")
except mongo_errors.PyMongoError:
    pass
# methana idan feedback
# --- Collections ---
feedbacks = mdb["feedbacks"]
try:
    feedbacks.create_index([("user_id", ASCENDING), ("created_at", ASCENDING)], name="uid_time")
except mongo_errors.PyMongoError:
    pass
@app.get("/feedback")
@login_required
def feedback_get():
    # Prefill from logged-in user
    return render_template("feedback.html", user=g.user)

@app.post("/feedback")
@login_required
def feedback_post():
    text = (request.form.get("feedback") or "").strip()
    if len(text) < 10:
        flash("Please write at least 10 characters so we can help properly.", "warning")
        return render_template("feedback.html", user=g.user, form=request.form), 400

    # Optional: tiny anti-spam/rate-limit (30s)
    last = feedbacks.find_one({"user_id": g.user["_id"]}, sort=[("created_at", -1)])
    if last and (dt.datetime.utcnow() - last["created_at"]).total_seconds() < 30:
        flash("You just sent feedback. Please wait a moment and try again.", "warning")
        return render_template("feedback.html", user=g.user, form=request.form), 429

    doc = {
        "_id": str(uuid.uuid4()),
        "user_id": g.user["_id"],
        "user_email": g.user.get("email"),
        "user_name": g.user.get("name"),
        "feedback": text,
        "created_at": dt.datetime.utcnow(),
    }
    feedbacks.insert_one(doc)
    flash("Thanks for your feedback! 💙", "success")
    return redirect(url_for("feedback_get"))

# Load the logged-in user, if any
@app.before_request
def load_user():
    uid = session.get("uid")
    g.user = users.find_one({"_id": uid}, {"password": 0}) if uid else None
MOBILE_RE = re.compile(r"^\+?\d{10,15}$")   # simple E.164-ish

def is_strong_password(p: str) -> list[str]:
    """Return a list of problems. Empty list means OK."""
    probs = []
    if len(p) < 8: probs.append("Password must be at least 8 characters.")
    if not re.search(r"[A-Z]", p): probs.append("Add at least one uppercase letter.")
    if not re.search(r"[a-z]", p): probs.append("Add at least one lowercase letter.")
    if not re.search(r"\d", p): probs.append("Add at least one number.")
    if not re.search(r"[^\w\s]", p): probs.append("Add at least one symbol.")
    return probs
# -------------------- Auth routes --------------------
@app.get("/register")
def register_get():
    if g.user: 
        return redirect(url_for("index"))
    return render_template("register.html")

@app.post("/register")
def register_post():
    if g.user:
        return redirect(url_for("index"))

    name     = (request.form.get("name") or "").strip()
    email    = (request.form.get("email") or "").strip().lower()
    mobile   = (request.form.get("mobile") or "").strip()
    pwd      = request.form.get("password") or ""
    confirm  = request.form.get("confirm") or ""

    errors = []

    # name
    if len(name) < 2:
        errors.append("Please enter your full name.")

    # email
    try:
        email = validate_email(email, check_deliverability=False).email
    except EmailNotValidError as e:
        errors.append(str(e))

    # mobile (optional but if provided, validate)
    if mobile and not MOBILE_RE.match(mobile):
        errors.append("Mobile must be 10–15 digits, optionally starting with +.")

    # password
    if pwd != confirm:
        errors.append("Passwords do not match.")
    errors += is_strong_password(pwd)

    if errors:
        return render_template("register.html", errors=errors, form=request.form)

    # insert
    try:
        role = "admin" if users.count_documents({}) == 0 else "user"  # first user becomes admin
        doc = {
            "_id": str(uuid.uuid4()),
            "name": name,
            "email": email,
            "mobile": mobile or None,
            "password": generate_password_hash(pwd),
            "role": role,
            "created_at": dt.datetime.utcnow(),
        }
        users.insert_one(doc)
    except mongo_errors.DuplicateKeyError as e:
        if "uniq_email" in str(e):
            errors.append("This email is already registered.")
        elif "uniq_mobile" in str(e):
            errors.append("This mobile number is already registered.")
        else:
            errors.append("Account already exists.")
        return render_template("register.html", errors=errors, form=request.form)

    # auto-login + toast
    session["uid"] = doc["_id"]
    flash("Account created successfully 🎉", "success")
    return redirect(url_for("index"))


@app.get("/login")
def login_get():
    if g.user:
        return redirect(url_for("index"))
    return render_template("login.html")

@app.post("/login")
def login_post():
    if g.user:
        return redirect(url_for("index"))

    identifier = (request.form.get("identifier") or "").strip().lower()
    pwd = request.form.get("password") or ""

    q = {"$or": [{"email": identifier}, {"mobile": identifier}]}
    u = users.find_one(q)
    if not u or not check_password_hash(u.get("password",""), pwd):
        return render_template("login.html",
                               errors=["Invalid credentials. Check your email/mobile and password."],
                               form=request.form)

    session["uid"] = u["_id"]
    # Instead of redirect, show popup then JS will redirect
    return render_template("login.html", success_login=True, user=u)


@app.get("/logout")
def logout():
    session.pop("uid", None)
    flash("Signed out successfully.", "info")
    return redirect(url_for("index"))
@app.get("/profile")
@login_required
def profile():
    # g.user is already loaded without password
    return render_template("profile.html")

@app.route("/profile/edit", methods=["GET", "POST"])
@login_required
def profile_edit():
    db_user = users.find_one({"_id": g.user["_id"]})  # includes password
    is_admin = (db_user.get("role") == "admin")

    if request.method == "GET":
        return render_template("profile_edit.html", user=g.user, is_admin=is_admin)

    # POST: collect fields
    name   = (request.form.get("name") or "").strip()
    email  = (request.form.get("email") or "").strip().lower()
    mobile = (request.form.get("mobile") or "").strip()

    cur_pwd = request.form.get("current_password") or ""
    new_pwd = request.form.get("new_password") or ""
    new_cf  = request.form.get("confirm_new") or ""

    errs = []
    if len(name) < 2:
        errs.append("Please enter a valid name.")

    if mobile:
        if not MOBILE_RE.match(mobile):
            errs.append("Mobile must be 10–15 digits (optional +).")

    update = {"name": name, "mobile": (mobile or None)}

    # Email change — admin only
    if email != g.user["email"]:
        if not is_admin:
            errs.append("Only an admin can change the email address.")
        else:
            try:
                email = validate_email(email, check_deliverability=False).email
                update["email"] = email
            except EmailNotValidError:
                errs.append("Invalid email address.")

    # Password change (optional)
    if cur_pwd or new_pwd or new_cf:
        if not check_password_hash(db_user.get("password",""), cur_pwd):
            errs.append("Current password is incorrect.")
        if new_pwd != new_cf:
            errs.append("New passwords do not match.")
        errs += is_strong_password(new_pwd)
        if not errs:
            update["password"] = generate_password_hash(new_pwd)

    if errs:
        for e in errs:
            flash(e, "danger")
        # return filled values
        filled = {**g.user, "name": name, "mobile": mobile, "email": email}
        return render_template("profile_edit.html", user=filled, is_admin=is_admin), 400

    try:
        users.update_one({"_id": g.user["_id"]}, {"$set": update})
        # refresh g.user for this request
        g.user = users.find_one({"_id": g.user["_id"]}, {"password": 0})
    except mongo_errors.DuplicateKeyError as e:
        if "uniq_mobile" in str(e):
            flash("This mobile number is already in use.", "danger")
        elif "uniq_email" in str(e):
            flash("This email is already in use.", "danger")
        else:
            flash("Update failed due to a duplicate value.", "danger")
        filled = {**g.user, "name": name, "mobile": mobile, "email": email}
        return render_template("profile_edit.html", user=filled, is_admin=is_admin), 400

    flash("Profile updated successfully 🎉", "success")
    return redirect(url_for("profile"))


# =========================================================
# Objective 1: Read & standardize datasets
# =========================================================
ALIASES = {
    "job": ["job title","job_title","title","job"],
    "purpose": ["purpose","use","use_case","role","category"],
    "case": ["case"],
    "cpu": ["cpu","processor"],
    "memory": ["memory","ram"],
    "monitor": ["monitor","display"],
    "motherboard": ["motherboard","mobo"],
    "os": ["os","operating system","windows","linux"],
    "power_supply": ["power supply","psu"],
    "ups": ["ups"],
    "video_card": ["video card","gpu","graphics","vga"],
    "internal_hd": ["internal hard drive","ssd","hdd","storage","drive"],
    "total_price": ["total price","price","total","cost","grand total"]
}

def read_any(path: str) -> pd.DataFrame:
    ext = os.path.splitext(path)[1].lower()
    if ext == ".csv":  return pd.read_csv(path)
    if ext in (".xlsx",".xls"): return pd.read_excel(path)
    raise ValueError(f"Unsupported file: {path}")

def find_col(df: pd.DataFrame, keys) -> Optional[str]:
    cols = {c.lower().strip(): c for c in df.columns}
    # exact
    for k in keys:
        lk = k.lower()
        if lk in cols: return cols[lk]
    # startswith
    for k in keys:
        for lc, orig in cols.items():
            if lc.startswith(k.lower()): return orig
    # contains
    for k in keys:
        for lc, orig in cols.items():
            if k.lower() in lc: return orig
    return None

def standardize_build_table(df: pd.DataFrame) -> pd.DataFrame:
    colmap = {
        "Job Title":           find_col(df, ALIASES["job"]) or ("Job Title" if "Job Title" in df.columns else None),
        "Purpose":             find_col(df, ALIASES["purpose"]) or ("Purpose" if "Purpose" in df.columns else None),
        "Case":                find_col(df, ALIASES["case"]),
        "CPU":                 find_col(df, ALIASES["cpu"]),
        "Memory":              find_col(df, ALIASES["memory"]),
        "Monitor":             find_col(df, ALIASES["monitor"]),
        "Motherboard":         find_col(df, ALIASES["motherboard"]),
        "OS":                  find_col(df, ALIASES["os"]),
        "Power Supply":        find_col(df, ALIASES["power_supply"]),
        "UPS":                 find_col(df, ALIASES["ups"]),
        "Video Card":          find_col(df, ALIASES["video_card"]),
        "Internal Hard Drive": find_col(df, ALIASES["internal_hd"]),
        "Total Price":         find_col(df, ALIASES["total_price"])
    }
    keep = [k for k,v in colmap.items() if v is not None]
    out = df[[colmap[k] for k in keep]].copy()
    out.columns = keep
    if "Total Price" in out.columns:
        out["Total Price"] = pd.to_numeric(out["Total Price"], errors="coerce")
        out = out.dropna(subset=["Total Price"])
    return out.reset_index(drop=True)

def load_datasets() -> Dict[str, pd.DataFrame]:
    low  = standardize_build_table(read_any(os.path.join(DATA_DIR, LOW_FILE)));  low["tier"]  = "Low-End"
    mid  = standardize_build_table(read_any(os.path.join(DATA_DIR, MID_FILE)));  mid["tier"]  = "Mid-Range"
    high = standardize_build_table(read_any(os.path.join(DATA_DIR, HIGH_FILE))); high["tier"] = "High-End"
    return {"Low-End": low, "Mid-Range": mid, "High-End": high}

DATASETS = load_datasets()

def full_options_from_column(col: str) -> List[str]:
    df_all = pd.concat(DATASETS.values(), ignore_index=True)
    if col not in df_all.columns: return []
    vals = (df_all[col].astype(str).dropna().str.strip()
            .replace("", np.nan).dropna().unique())
    return sorted(vals, key=lambda s: s.lower())

CPU_OPTIONS    = ["Any"] + full_options_from_column("CPU")
GPU_OPTIONS    = ["Any"] + full_options_from_column("Video Card")
MEM_OPTIONS    = ["Any"] + full_options_from_column("Memory")
JOB_TITLE_OPTS = full_options_from_column("Job Title")
PURPOSE_OPTS   = full_options_from_column("Purpose")

# =========================================================
# Objective 1: Build selection + tier prediction
# =========================================================
def choose_build(tier: str, search_text: str, budget: float,
                 cpu_lock: Optional[str], gpu_lock: Optional[str], mem_lock: Optional[str],
                 top_k: int = 1) -> pd.DataFrame:
    df = DATASETS.get(tier, pd.DataFrame()).copy()
    if df.empty: return df

    txt = (search_text or "").strip()
    has_locks = any(x and x != "Any" for x in [cpu_lock, gpu_lock, mem_lock])

    def subfilt(col, val):
        return df[col].astype(str).str.contains(str(val), case=False, na=False)

    if has_locks:
        # Respect locks strictly; do NOT drop them if nothing remains.
        base = df.copy()
        if cpu_lock and cpu_lock != "Any" and "CPU" in base.columns:
            base = base[subfilt("CPU", cpu_lock)]
        if gpu_lock and gpu_lock != "Any" and "Video Card" in base.columns:
            base = base[subfilt("Video Card", gpu_lock)]
        if mem_lock and mem_lock != "Any" and "Memory" in base.columns:
            base = base[subfilt("Memory", mem_lock)]
        df = base
    else:
        if txt:
            mask = pd.Series([True]*len(df))
            if "Job Title" in df.columns: mask &= df["Job Title"].astype(str).str.contains(txt, case=False, na=False)
            if "Purpose"  in df.columns:  mask |= df["Purpose"].astype(str).str.contains(txt, case=False, na=False)
            sub = df[mask]
            if not sub.empty: df = sub

    # Prefer builds under/at budget
    under = df[df["Total Price"] <= budget] if "Total Price" in df.columns else pd.DataFrame()
    if not under.empty:
        return under.sort_values("Total Price", ascending=False).head(top_k)

    # Otherwise choose the nearest to budget
    if "Total Price" in df.columns and not df.empty:
        df = df.assign(_diff=(df["Total Price"] - budget).abs())
        return df.sort_values("_diff").drop(columns=["_diff"]).head(top_k)

    return df.head(top_k)

def predict_tier(role_text: str, budget_value: float) -> str:
    X = pd.DataFrame([{"role": role_text if role_text.strip() else "general",
                       "budget": float(budget_value)}])
    try:
        return PIPE.predict(X)[0]
    except Exception:
        return "Mid-Range"

# ---- price tail helpers (Objective 1 cards) ----
COMPONENT_KEYS_ORDER = [
    "Case","CPU","Memory","Monitor","Motherboard","OS",
    "Power Supply","UPS","Video Card","Internal Hard Drive"
]
PRICE_TAIL_RE = re.compile(r'\s*[-–]?\s*(\d+(?:\.\d+)?)\s*$')

def extract_price_tail(text: str) -> Optional[float]:
    if text is None or (isinstance(text, float) and np.isnan(text)): return None
    m = PRICE_TAIL_RE.search(str(text))
    return float(m.group(1)) if m else None

def strip_price_tail(text: str) -> str:
    if text is None or (isinstance(text, float) and np.isnan(text)): return ""
    return PRICE_TAIL_RE.sub("", str(text)).strip()

# =========================================================
# Title matching + AI suggest (Objective 1)
# =========================================================
def best_title_match(candidate: str, pool: List[str], cutoff: float = 0.60) -> Optional[str]:
    if not candidate or not pool:
        return None
    norm = candidate.strip().lower()
    for t in pool:
        if t.strip().lower() == norm:
            return t
    matches = difflib.get_close_matches(candidate, pool, n=1, cutoff=cutoff)
    return matches[0] if matches else None

def local_quick_suggest(text: str) -> str:
    t = (text or "").strip().lower()
    if len(t) < 6:
        return "- What tasks will you do?\n- Which apps/tools will you use?"
    pairs = [
        (["teach","teacher","class","student","school"], "Teacher / Office & Online Lessons"),
        (["game","gaming","stream"], "Gaming / Esports"),
        (["edit","video","premiere","davinci","after effects"], "Video Editing / Content Creation"),
        (["photo","photoshop","lightroom"], "Photo Editing / Design"),
        (["cad","solidworks","autocad","fusion","revit"], "CAD / 3D Design"),
        (["code","developer","programming","python","java","vscode"], "Software Development"),
        (["office","excel","word","powerpoint"], "Office Productivity"),
        (["research","web","browsing"], "Research & Web"),
        (["data","ml","ai","notebook","jupyter"], "Data Science / ML")
    ]
    for keys, label in pairs:
        if any(k in t for k in keys):
            return label[:48]
    words = re.sub(r"\s+", " ", t).strip().split(" ")
    return " ".join(words[:8])
@app.post("/ai/explain_component")
def ai_explain_component():
    """Explain a selected PC component in simple English.
    Body: {"key":"cpu|gpu|memory|...","name":"ASRock B660M Pro RS"}
    """
    data = request.get_json(force=True) or {}
    key  = str(data.get("key", "")).strip()
    name = str(data.get("name", "")).strip()
    if not name:
        return jsonify({"ok": False, "error": "Missing component name"}), 400

    # Local fallback text
    def local_explain(k, n):
        base = {
            "cpu": "The CPU is the computer’s brain. {n} handles general tasks; faster CPUs help with gaming or editing.",
            "gpu": "The GPU draws graphics. {n} is fine for basic visuals; modern games or 3D tools need stronger GPUs.",
            "memory": "RAM lets apps run together. {n} is your RAM; more/faster RAM improves multitasking responsiveness.",
            "storage": "Storage holds your files/apps. {n} stores data; SSDs feel faster, HDDs are cheaper for capacity.",
            "motherboard": "The motherboard connects parts. {n} must match your CPU/RAM and provides ports and slots.",
            "psu": "The PSU powers the PC. {n} should reliably supply the required wattage with some safety headroom.",
            "case": "The case houses the parts. {n} affects airflow, noise and looks.",
            "monitor": "The monitor displays your work. {n} defines size, resolution and refresh rate.",
            "os": "The OS is your daily system. {n} provides the interface, apps, drivers and updates.",
            "ups": "A UPS keeps the PC on during brief power cuts. {n} helps prevent sudden shutdowns."
        }
        t = base.get(k.lower(), "This is a PC component. {n} is one option; choose based on budget and needs.")
        return t.replace("{n}", n)

    explanation = None
    try:
        if GEMINI_API_KEY:
            import google.generativeai as genai
            genai.configure(api_key=GEMINI_API_KEY)
            model = genai.GenerativeModel("gemini-1.5-flash")
            prompt = (
                "Explain this PC component in simple English, 1–2 sentences (<=40 words), "
                "no marketing, friendly for students.\n"
                f"Component type: {key or 'component'}\n"
                f"Name: {name}\n"
                "Answer with only the explanation."
            )
            resp = model.generate_content(prompt)
            explanation = (getattr(resp, "text", "") or "").strip()
    except Exception:
        explanation = None

    if not explanation:
        explanation = local_explain(key, name)

    return jsonify({"ok": True, "explanation": explanation})


@app.post("/ai_suggest")
def ai_suggest():
    data = request.get_json(force=True) or {}
    text = str(data.get("text") or "").strip()

    if not text:
        sug = "- What tasks will you do?\n- Which apps/tools will you use?"
        return jsonify({"suggestion": sug, "matched": ""})

    try:
        if GEMINI_API_KEY:
            import google.generativeai as genai
            genai.configure(api_key=GEMINI_API_KEY)
            model = genai.GenerativeModel("gemini-1.5-flash")
            prompt = f"""You convert a user's description into a concise job title/purpose (<= 6 words).
Return ONLY the title, no bullets or extra text.

User description:
\"\"\"{text}\"\"\""""
            resp = model.generate_content(prompt)
            raw = (getattr(resp, "text", "") or "").strip()
            suggestion = raw.splitlines()[0].strip() if raw else local_quick_suggest(text)
        else:
            suggestion = local_quick_suggest(text)
    except Exception:
        suggestion = local_quick_suggest(text)

    matched = best_title_match(suggestion, JOB_TITLE_OPTS) or best_title_match(text, JOB_TITLE_OPTS) or ""
    return jsonify({"suggestion": suggestion, "matched": matched})

@app.get("/api/titles")
def api_titles():
    q = (request.args.get("q") or "").strip().lower()
    try:
        limit = int(request.args.get("limit", 30))
    except Exception:
        limit = 30
    pool = JOB_TITLE_OPTS or []
    if not q:
        results = pool[:limit]
    else:
        results = sorted([t for t in pool if q in t.lower()])[:limit]
    return jsonify(results)

# =========================================================
# Objective 2&3 helpers (dropdown options + recompute)
# =========================================================
def _options_for_names_23(comp_key: str, top_n: int = 200):
    if RECOMMENDER is None:
        return []
    df = RECOMMENDER.components[comp_key].copy()
    name_col = NAME_COLS_23.get(comp_key, "name")

    for c in ("price_actual", "perf_score_0_100", "value_score"):
        if c in df.columns:
            df[c] = pd.to_numeric(df[c], errors="coerce")

    if "value_score" in df.columns and df["value_score"].notna().any():
        df = df.sort_values(["value_score", "price_actual"], ascending=[False, True])
    elif "price_actual" in df.columns:
        df = df.sort_values("price_actual", ascending=True)

    opts = []
    for idx, row in df.head(top_n).iterrows():
        name  = str(row.get(name_col, "(unknown)"))
        price = row.get("price_actual", np.nan)
        perf  = row.get("perf_score_0_100", np.nan)
        label = name
        if pd.notna(price): label += f" — ${int(round(price))}"
        if pd.notna(perf):  label += f" — Perf {round(float(perf),1)}"

        pos = RECOMMENDER.components[comp_key].index.get_loc(idx)
        opts.append((label, int(pos)))
    return opts

def _default_choice_23():
    if RECOMMENDER is None:
        return {k: 0 for k in ["cpu","gpu","memory","motherboard","storage","case","psu","monitor","os","ups"]}
    choice = RECOMMENDER.recommend_by_budget(float(TIER_BUDGETS_23.get("mid", 700)))
    return {k: int(v) for k, v in choice.items()}

def _make_build_from_choice(choice: Dict[str, int]):
    b = RECOMMENDER.make_build(choice)
    issues = RECOMMENDER.check_compat(choice)
    summary = f"Perf: {b['perf_score']}/100 | FPS: {b['fps']} | Price: ${b['total_price']:.2f} | Value: {b['value_score']:.2f}"
    totals = {"perf": b["perf_score"], "fps": b["fps"], "price": b["total_price"], "value": b["value_score"]}
    return b["table"], summary, issues, totals

# =========================================================
# Load Objectives 2 & 3 unified bundle (cloudpickle; single source of truth)
# =========================================================
RECOMMENDER = None
NAME_COLS_23 = {}
TIER_BUDGETS_23 = {"low": 500, "mid": 700, "high": 1500}
COMPONENT_MODELS = {}

try:
    import cloudpickle
    with open(RECOM_PKL, "rb") as f:
        SYS = cloudpickle.load(f)

    # Accept either a dict bundle OR a direct recommender object
    if isinstance(SYS, dict):
        RECOMMENDER      = SYS.get("build_recommender") or SYS.get("recommender") or SYS.get("model")
        NAME_COLS_23     = SYS.get("name_cols", {})
        TIER_BUDGETS_23  = SYS.get("tier_budgets", TIER_BUDGETS_23)
        COMPONENT_MODELS = SYS.get("component_models", {})
    else:
        # Assume it's already the recommender instance
        RECOMMENDER = SYS
        # Try to discover optional fields on the object
        if hasattr(RECOMMENDER, "name_cols"):
            NAME_COLS_23 = getattr(RECOMMENDER, "name_cols")
        if hasattr(RECOMMENDER, "tier_budgets"):
            TIER_BUDGETS_23 = getattr(RECOMMENDER, "tier_budgets") or TIER_BUDGETS_23
        if hasattr(RECOMMENDER, "component_models"):
            COMPONENT_MODELS = getattr(RECOMMENDER, "component_models") or {}

    if RECOMMENDER is None:
        raise ValueError("Unified bundle loaded but no recommender object found")

    print(f"[OBJ23] Loaded unified bundle with cloudpickle: {RECOM_PKL}")

except FileNotFoundError:
    print(f"[OBJ23] WARNING: File not found: {RECOM_PKL}")
except Exception as e:
    print(f"[OBJ23] WARNING: Could not load {RECOM_PKL} with cloudpickle: {e}")

# =========================================================
# Routes — Objective 1 (existing)
# =========================================================
@app.get("/")
def index():
    return render_template(
        "index.html",
        cpu_options=CPU_OPTIONS,
        gpu_options=GPU_OPTIONS,
        mem_options=MEM_OPTIONS,
        job_title_options=JOB_TITLE_OPTS,
        purpose_options=PURPOSE_OPTS,
        rate_default=350.0,
        build_cards=None,
        csv_data="",
        show_popup=False
    )

@app.post("/recommend")
def recommend():
    form = request.form
    text = form.get("text", "").strip()
    try:
        bmin = float(form.get("budget_min") or 0)
        bmax = float(form.get("budget_max") or 0)
        if bmin > bmax: bmin, bmax = bmax, bmin
    except Exception:
        bmin, bmax = 0.0, 0.0

    cpu  = form.get("cpu")  or "Any"
    gpu  = form.get("gpu")  or "Any"
    mem  = form.get("mem")  or "Any"
    topn = int(form.get("topn") or 1)

    if bmax <= 0:
        return render_template("index.html",
            error="Please enter a valid positive price range.",
            cpu_options=CPU_OPTIONS, gpu_options=GPU_OPTIONS, mem_options=MEM_OPTIONS,
            job_title_options=JOB_TITLE_OPTS, purpose_options=PURPOSE_OPTS,
            rate_default=350.0, build_cards=None, csv_data="", show_popup=False
        )

    budget_mid = (bmin + bmax) / 2.0
    tier = predict_tier(text or "general", budget_mid)

    # --- selection + popup logic ---
    show_popup = False
    initial = choose_build(tier, text, float(bmax), cpu, gpu, mem, top_k=topn)

    if not initial.empty and "Total Price" in initial.columns:
        inside = initial[(initial["Total Price"] >= bmin) & (initial["Total Price"] <= bmax)]
        if not inside.empty:
            df = inside
        else:
            # We have builds (possibly due to locks), but none fit strictly inside the range
            df = initial
            show_popup = True
    else:
        # Nothing at all (e.g., locks too strict)
        df = initial
        show_popup = True

    note = ""
    build_cards = []
    csv_buf = io.StringIO()

    if df.empty:
        note  = f"Predicted tier: {tier} — no builds matched ${bmin:.0f}–${bmax:.0f}."
        csv_str = ""
    else:
        order = ["Job Title","Purpose","Case","CPU","Memory","Monitor","Motherboard","OS",
                 "Power Supply","UPS","Video Card","Internal Hard Drive","Total Price"]
        cols  = [c for c in order if c in df.columns]
        table = df[cols].reset_index(drop=True)

        if show_popup:
            note = (f"Predicted tier: {tier} — none strictly within ${bmin:.0f}–${bmax:.0f}. "
                    f"Showing closest to the range (see popup).")
        else:
            note = f"Predicted tier: {tier} | Price range: ${bmin:.0f}–${bmax:.0f} | Showing {len(table)} build(s)."

        for _, row in table.iterrows():
            comps = []
            for label in COMPONENT_KEYS_ORDER:
                if label in table.columns:
                    val  = row.get(label)
                    name = strip_price_tail(val)
                    usd  = extract_price_tail(val)
                    comps.append({"label": label, "name": name, "usd": usd})
            build_cards.append({
                "job_title": row.get("Job Title", ""),
                "purpose":   row.get("Purpose", ""),
                "components": comps,
                "total_usd": float(row.get("Total Price", 0.0)) if "Total Price" in table.columns else 0.0
            })

        table.to_csv(csv_buf, index=False)
        csv_str = csv_buf.getvalue()

    return render_template("index.html",
        note=note,
        build_cards=build_cards,
        csv_data=csv_str,
        rate_default=350.0,
        cpu_options=CPU_OPTIONS, gpu_options=GPU_OPTIONS, mem_options=MEM_OPTIONS,
        job_title_options=JOB_TITLE_OPTS, purpose_options=PURPOSE_OPTS,
        text_prefill=text, bmin_prefill=bmin, bmax_prefill=bmax,
        cpu_prefill=cpu, gpu_prefill=gpu, mem_prefill=mem, topn_prefill=topn,
        show_popup=show_popup
    )

@app.post("/download")
def download():
    csv_data = request.form.get("csv_data", "")
    if not csv_data:
        csv_data = "No data\n"
    mem = io.BytesIO(csv_data.encode("utf-8"))
    return send_file(mem, mimetype="text/csv", as_attachment=True, download_name="recommended_builds.csv")

# =========================================================
# Routes — Objectives 2 & 3
# =========================================================
@app.get("/customize")
def customize_get():
    if RECOMMENDER is None:
        return render_template("customize.html", error="Unified model not loaded. Put pcbuild_system.pkl in /models.")
    default = _default_choice_23()
    options = {
        "cpu": _options_for_names_23("cpu"),
        "gpu": _options_for_names_23("gpu"),
        "memory": _options_for_names_23("memory"),
        "motherboard": _options_for_names_23("motherboard"),
        "storage": _options_for_names_23("storage"),
        "case": _options_for_names_23("case"),
        "psu": _options_for_names_23("psu"),
        "monitor": _options_for_names_23("monitor"),
        "os": _options_for_names_23("os"),
        "ups": _options_for_names_23("ups"),
    }
    return render_template("customize.html",
                           options=options, choice=default,
                           table=None, summary=None, issues=[], totals=None, csv_data="")

@app.post("/customize")
def customize_post():
    if RECOMMENDER is None:
        return render_template("customize.html", error="Unified model not loaded.")

    form = request.form
    choice = {
        "cpu": int(form.get("cpu", 0)),
        "gpu": int(form.get("gpu", 0)),
        "memory": int(form.get("memory", 0)),
        "motherboard": int(form.get("motherboard", 0)),
        "storage": int(form.get("storage", 0)),
        "case": int(form.get("case", 0)),
        "psu": int(form.get("psu", 0)),
        "monitor": int(form.get("monitor", 0)),
        "os": int(form.get("os", 0)),
        "ups": int(form.get("ups", 0)),
    }

    # Check if the user wants to send the build to compare
    if "send_to_compare" in form:
        build_slot = form.get("build_slot", "a")  # Default to Build A
        # Redirect to compare page with the choice as query parameters
        query_params = {f"{build_slot}_{k}": v for k, v in choice.items()}
        return redirect(url_for("compare", **query_params))

    # Generate the build table and CSV
    table, summary, issues, totals = _make_build_from_choice(choice)
    csv_buf = io.StringIO()
    table.to_csv(csv_buf, index=False)
    csv_str = csv_buf.getvalue()

    options = {
        "cpu": _options_for_names_23("cpu"),
        "gpu": _options_for_names_23("gpu"),
        "memory": _options_for_names_23("memory"),
        "motherboard": _options_for_names_23("motherboard"),
        "storage": _options_for_names_23("storage"),
        "case": _options_for_names_23("case"),
        "psu": _options_for_names_23("psu"),
        "monitor": _options_for_names_23("monitor"),
        "os": _options_for_names_23("os"),
        "ups": _options_for_names_23("ups"),
    }
    return render_template("customize.html",
        options=options, choice=choice,
        table=table.to_dict(orient="records"),
        summary=summary, issues=issues, totals=totals, csv_data=csv_str
    )

@app.post("/customize/download")
def customize_download():
    csv_data = request.form.get("csv_data", "")
    if not csv_data:
        csv_data = "No data\n"
    mem = io.BytesIO(csv_data.encode("utf-8"))
    return send_file(mem, mimetype="text/csv", as_attachment=True, download_name="customized_build.csv")
# ------------------------ NEW: Education page + Gemini endpoints ------------------------

@app.get("/learn")
def learn():
    """Education hub: explanations, compatibility insights, and chatbot."""
    return render_template("learn.html")

@app.post("/ai/compatibility")
def ai_compatibility():
    """
    Analyze free-text parts list OR structured items.
    Body (either/or):
      {"text": "...free text describing parts..."}
      {"items":[{"type":"cpu","name":"Ryzen 5 5600"}, {"type":"motherboard","name":"B450"}]}
    """
    data = request.get_json(force=True) or {}
    text = (data.get("text") or "").strip()
    items = data.get("items") or []

    # Build a compact description for the model (or fallback)
    if not text and items:
        text = "; ".join([f"{it.get('type','component')}: {it.get('name','')}" for it in items])

    if not text:
        return jsonify({"ok": False, "error": "Please provide components text or items."}), 400

    reply = None
    try:
        if GEMINI_API_KEY:
            import google.generativeai as genai
            genai.configure(api_key=GEMINI_API_KEY)
            model = genai.GenerativeModel("gemini-1.5-flash")
            prompt = (
                "You are a PC-building tutor. Read the user's description of parts and provide:\n"
                "1) Compatibility notes (CPU↔motherboard socket/chipset, RAM gen/speed, PSU wattage, case size, GPU clearance, OS, UPS).\n"
                "2) Performance expectations & obvious bottlenecks.\n"
                "3) Clear actions if something is incompatible.\n"
                "Keep it concise with bullet points.\n\n"
                f"User parts/description:\n{text}\n"
            )
            resp = model.generate_content(prompt)
            reply = (getattr(resp, "text", "") or "").strip()
    except Exception:
        reply = None

    if not reply:
        # Friendly fallback
        reply = (
            "• Check CPU ↔ motherboard socket/chipset support.\n"
            "• Match RAM generation (DDR3/4/5) and speed the board supports.\n"
            "• Ensure PSU wattage + headroom for the GPU/CPU.\n"
            "• Case must fit motherboard size (ATX/mATX/ITX) and GPU length/cooler height.\n"
            "• For older chipsets, confirm BIOS support for newer CPUs.\n"
            "• If any item is unclear, share exact model numbers for precise guidance."
        )

    return jsonify({"ok": True, "analysis": reply})


@app.post("/ai/edu_chat")
def ai_edu_chat():
    """
    Simple education chatbot.
    Body: {"messages":[{"role":"user|assistant","content":"..."}, ...], "text":"current user msg"}
    Returns: {"ok":true, "reply":"..."}
    """
    data = request.get_json(force=True) or {}
    history = data.get("messages") or []
    user_text = (data.get("text") or "").strip()
    if not user_text:
        return jsonify({"ok": False, "error": "Missing message"}), 400

    # Build a compact chat transcript for the model
    transcript = ""
    for m in history[-8:]:
        r = (m.get("role") or "").lower()
        c = m.get("content") or ""
        if r in ("user", "assistant"):
            transcript += f"{r.title()}: {c}\n"
    transcript += f"User: {user_text}\nAssistant:"

    reply = None
    try:
        if GEMINI_API_KEY:
            import google.generativeai as genai
            genai.configure(api_key=GEMINI_API_KEY)
            model = genai.GenerativeModel("gemini-1.5-flash")
            sys = ("You are a friendly 'Computer Education' tutor. "
                   "Explain clearly with short steps, avoid marketing, and offer examples.")
            resp = model.generate_content([sys, transcript])
            reply = (getattr(resp, "text", "") or "").strip()
    except Exception:
        reply = None

    if not reply:
        reply = "I’m here to help! Ask about components, compatibility, or building basics."

    return jsonify({"ok": True, "reply": reply})
# ---------------------------------------------------------------------------------------
# ------------------------ NEW: generic translator ------------------------
@app.post("/ai/translate")
def ai_translate():
    """
    Translate text to a target language (default Sinhala).
    Body: {"text":"...","target":"si"}
    Returns: {"ok":true,"translated":"..."}
    """
    data = request.get_json(force=True) or {}
    text = (data.get("text") or "").strip()
    target = (data.get("target") or "si").strip().lower()
    if not text:
        return jsonify({"ok": False, "error": "Missing text"}), 400

    translated = None
    try:
        if GEMINI_API_KEY:
            import google.generativeai as genai
            genai.configure(api_key=GEMINI_API_KEY)
            model = genai.GenerativeModel("gemini-1.5-flash")
            prompt = (
                "Translate the following content to the target language while keeping bullet points, "
                "numbers, line breaks and technical terms sensible. Do NOT add extra commentary.\n"
                f"Target language code: {target}\n\n"
                f"TEXT:\n{text}"
            )
            resp = model.generate_content(prompt)
            translated = (getattr(resp, "text", "") or "").strip()
    except Exception:
        translated = None

    if not translated:
        # Friendly fallback: return original so UI still works
        translated = "⚠️ Translation service unavailable right now.\n\n" + text

    return jsonify({"ok": True, "translated": translated})
# ------------------------------------------------------------------------

@app.route("/compare", methods=["GET", "POST"])
def compare():
    if RECOMMENDER is None:
        return render_template("compare.html", error="Unified model not loaded.")
    
    options = {k: _options_for_names_23(k) for k in ["cpu","gpu","memory","motherboard","storage","case","psu","monitor","os","ups"]}
    default = _default_choice_23()
    
    # Initialize choices, checking for query parameters from customize
    a_choice = default.copy()
    b_choice = default.copy()
    
    # Update choices based on query parameters (from /customize redirect)
    for key in default.keys():
        if f"a_{key}" in request.args:
            a_choice[key] = int(request.args.get(f"a_{key}", default[key]))
        if f"b_{key}" in request.args:
            b_choice[key] = int(request.args.get(f"b_{key}", default[key]))
    
    result = None
    if request.method == "POST":
        def parse(prefix):
            return {
                "cpu": int(request.form.get(f"{prefix}_cpu", 0)),
                "gpu": int(request.form.get(f"{prefix}_gpu", 0)),
                "memory": int(request.form.get(f"{prefix}_memory", 0)),
                "motherboard": int(request.form.get(f"{prefix}_motherboard", 0)),
                "storage": int(request.form.get(f"{prefix}_storage", 0)),
                "case": int(request.form.get(f"{prefix}_case", 0)),
                "psu": int(request.form.get(f"{prefix}_psu", 0)),
                "monitor": int(request.form.get(f"{prefix}_monitor", 0)),
                "os": int(request.form.get(f"{prefix}_os", 0)),
                "ups": int(request.form.get(f"{prefix}_ups", 0)),
            }
        a_choice = parse("a")
        b_choice = parse("b")

        a_table, a_sum, a_issues, a_tot = _make_build_from_choice(a_choice)
        b_table, b_sum, b_issues, b_tot = _make_build_from_choice(b_choice)

        cmp_rows = [
            {"Metric":"Perf(0-100)", "A":a_tot["perf"], "B":b_tot["perf"]},
            {"Metric":"FPS",         "A":a_tot["fps"],  "B":b_tot["fps"]},
            {"Metric":"Price (USD)", "A":a_tot["price"],"B":b_tot["price"]},
            {"Metric":"Value",       "A":a_tot["value"],"B":b_tot["value"]},
        ]
        result = {
            "a": {"table": a_table.to_dict(orient="records"), "summary": a_sum, "issues": a_issues},
            "b": {"table": b_table.to_dict(orient="records"), "summary": b_sum, "issues": b_issues},
            "cmp": cmp_rows
        }

    return render_template("compare.html",
                           options=options, a_choice=a_choice, b_choice=b_choice, result=result)

# =========================================================
# Main
# =========================================================
if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=True)
