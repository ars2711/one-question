from __future__ import annotations

import os
import hashlib
import json
import secrets
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from flask import Flask, jsonify, make_response, redirect, render_template, request, session, url_for, g
from flask_cors import CORS

# Allow running as: `python backend/app.py`
if __name__ == "__main__" and __package__ is None:
    sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from backend import db
from backend.clustering import aggregate_responses, where_you_stand
from backend.week import current_week_start_date, label_for_week_start, week_expires_at_iso
try:
    from deep_translator import GoogleTranslator
    HAS_TRANSLATOR = True
except ImportError:
    HAS_TRANSLATOR = False

# Simple in-memory translation cache (deep-translator) to avoid hitting rate limits
# Key: (text, dest_lang), Value: translated_text
_TRANS_CACHE: dict[tuple[str, str], str] = {}

def _translate_text(text: str, dest_lang: str) -> str:
    if not HAS_TRANSLATOR or not text or dest_lang in ("en", "auto", ""):
        return text
    
    # Check cache
    key = (text, dest_lang)
    if key in _TRANS_CACHE:
        return _TRANS_CACHE[key]
    
    try:
        # Limit length to avoid abuse
        if len(text) > 1000:
            return text
        
        translated = GoogleTranslator(source='auto', target=dest_lang).translate(text)
        if translated:
            _TRANS_CACHE[key] = translated
            return translated
    except Exception as e:
        # Fallback to original
        print(f"Translation error: {e}")
        pass
    
    return text

def create_app() -> Flask:
    app = Flask(
        __name__,
        template_folder=os.path.join(os.path.dirname(__file__), "..", "frontend", "templates"),
        static_folder=os.path.join(os.path.dirname(__file__), "..", "frontend", "static"),
        static_url_path="/static",
    )

    # Admin auth uses signed cookie sessions.
    # Set `FLASK_SECRET_KEY` in production.
    app.secret_key = os.environ.get("FLASK_SECRET_KEY", "dev-unsafe-secret-key-change-me")
    app.config.update(
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
    )

    CORS(app, resources={r"/api/*": {"origins": "*"}})

    db.init_db()
    db.ensure_seed_week()

    COOKIE_SID = "oq_sid"

    # Keep rollover checks cheap: at most once per local calendar day.
    _rollover_check_state: dict[str, str | None] = {"date": None}

    def _get_or_create_sid() -> tuple[str, bool]:
        existing = request.cookies.get(COOKIE_SID)
        if existing and len(existing) >= 16:
            return existing, False
        return secrets.token_urlsafe(24), True

    def _ip_hash() -> str:
        # Avoid storing raw IP. Hash with salt.
        salt = os.environ.get("IP_HASH_SALT", "dev-salt")
        ip = request.headers.get("X-Forwarded-For", request.remote_addr or "")
        ip = (ip.split(",")[0] or "").strip()
        raw = (salt + "|" + ip).encode("utf-8")
        return hashlib.sha256(raw).hexdigest()

    @app.before_request
    def _attach_anon_context():
        sid, created = _get_or_create_sid()
        g.oq_sid = sid
        g._set_sid_cookie = created
        g.ip_hash = _ip_hash()

    def _split_options_text(options_text: str | None) -> list[str]:
        if not options_text:
            return []
        return [ln.strip() for ln in str(options_text).splitlines() if ln.strip()]

    def _pick_next_week_question(conn) -> dict[str, Any]:
        """Pick the next weekly question.

        Priority:
        1) Oldest active item in question_pool
        2) Oldest unused question_suggestion
        3) Fallback placeholder (admin should add to pool)

        Returns a dict with: question_text, question_type, options(list), options_text,
        source_pool_id, source_suggestion_id.
        """
        pool = conn.execute(
            """
            SELECT id, question_text, question_type, options_text
            FROM question_pool
            WHERE is_active = 1
            ORDER BY created_at ASC, id ASC
            LIMIT 1
            """
        ).fetchone()
        if pool:
            return {
                "question_text": pool["question_text"],
                "question_type": (pool["question_type"] or "free_text").strip() or "free_text",
                "options_text": pool["options_text"],
                "options": _split_options_text(pool["options_text"]),
                "source_pool_id": int(pool["id"]),
                "source_suggestion_id": None,
            }

        sug = conn.execute(
            """
            SELECT id, suggestion_text, suggested_type, suggested_options_text
            FROM question_suggestions
            WHERE is_used = 0
            ORDER BY created_at ASC, id ASC
            LIMIT 1
            """
        ).fetchone()
        if sug:
            return {
                "question_text": sug["suggestion_text"],
                "question_type": (sug["suggested_type"] or "free_text").strip() or "free_text",
                "options_text": sug["suggested_options_text"],
                "options": _split_options_text(sug["suggested_options_text"]),
                "source_pool_id": None,
                "source_suggestion_id": int(sug["id"]),
            }

        return {
            "question_text": "No questions left in the pool yet. Add one in Admin → Question Pool.",
            "question_type": "free_text",
            "options_text": None,
            "options": [],
            "source_pool_id": None,
            "source_suggestion_id": None,
        }

    def _record_used_question(
        conn,
        *,
        week_id: int,
        week_start_date: str,
        question_text: str,
        question_type: str,
        options_text: str | None,
        source_pool_id: int | None,
        source_suggestion_id: int | None,
    ) -> None:
                conn.execute(
                        """
                        INSERT INTO used_questions (
                            question_text, question_type, options_text,
                            used_week_start_date, week_id, source_pool_id, source_suggestion_id, created_at
                        )
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(week_id) DO UPDATE SET
                            question_text = excluded.question_text,
                            question_type = excluded.question_type,
                            options_text = excluded.options_text,
                            used_week_start_date = excluded.used_week_start_date,
                            source_pool_id = COALESCE(excluded.source_pool_id, used_questions.source_pool_id),
                            source_suggestion_id = COALESCE(excluded.source_suggestion_id, used_questions.source_suggestion_id)
                        """,
                        (
                                question_text,
                                question_type,
                                options_text,
                                week_start_date,
                                week_id,
                                source_pool_id,
                                source_suggestion_id,
                                db.utc_now_iso(),
                        ),
                )

    @app.before_request
    def _auto_rollover_week_if_needed():
        # Avoid doing any DB work for static assets.
        if request.path.startswith("/static/"):
            return None

        today_iso = date.today().isoformat()
        if _rollover_check_state.get("date") == today_iso:
            return None
        _rollover_check_state["date"] = today_iso

        new_week_start = current_week_start_date(date.today())
        with db.connect() as conn:
            current = _get_current_week_row(conn)
            if not current:
                db.ensure_seed_week()
                current = _get_current_week_row(conn)
            if not current:
                return None

            if current["week_start_date"] == new_week_start:
                return None

            # Roll to the new week using pool/suggestions.
            picked = _pick_next_week_question(conn)
            rolled, new_week_id = _roll_or_update_week(
                picked["question_text"],
                picked["question_type"],
                picked["options"],
            )
            if rolled:
                _record_used_question(
                    conn,
                    week_id=int(new_week_id),
                    week_start_date=new_week_start,
                    question_text=picked["question_text"],
                    question_type=picked["question_type"],
                    options_text=picked["options_text"],
                    source_pool_id=picked["source_pool_id"],
                    source_suggestion_id=picked["source_suggestion_id"],
                )
                if picked["source_pool_id"] is not None:
                    conn.execute("DELETE FROM question_pool WHERE id = ?", (picked["source_pool_id"],))
                if picked["source_suggestion_id"] is not None:
                    conn.execute(
                        "UPDATE question_suggestions SET is_used = 1, is_reviewed = 1 WHERE id = ?",
                        (picked["source_suggestion_id"],),
                    )
                conn.commit()

        return None

    def _maybe_set_sid_cookie(resp):
        if getattr(g, "_set_sid_cookie", False):
            # Persist for ~180 days.
            resp.set_cookie(COOKIE_SID, g.oq_sid, max_age=180 * 24 * 3600, httponly=False, samesite="Lax")
        return resp

    def _parse_iso_dt(value: str | None) -> datetime | None:
        if not value:
            return None
        try:
            return datetime.fromisoformat(value)
        except Exception:
            return None

    def _is_expired(expires_at: str | None) -> bool:
        dt = _parse_iso_dt(expires_at)
        if not dt:
            return False
        now = datetime.now(timezone.utc)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return now >= dt

    @app.get("/")
    def home_page():
        public_base_url = (os.environ.get("PUBLIC_BASE_URL") or request.url_root or "").rstrip("/")
        canonical_url = os.environ.get("CANONICAL_URL") or (public_base_url + "/" if public_base_url else "/")

        meta_title = os.environ.get("META_TITLE", "One Question")
        meta_description = os.environ.get(
            "META_DESCRIPTION",
            "One question each week — share your honest answer and see the community’s aggregated insights.",
        )
        meta_image_url = os.environ.get("META_IMAGE_URL")
        if not meta_image_url:
            default_image_path = "/static/og-image.svg"
            if public_base_url:
                # Social platforms prefer absolute URLs.
                meta_image_url = f"{public_base_url}{default_image_path}"
            else:
                meta_image_url = default_image_path

        meta_site_name = os.environ.get("META_SITE_NAME", meta_title)
        meta_twitter_site = os.environ.get("META_TWITTER_SITE", "")
        meta_twitter_creator = os.environ.get("META_TWITTER_CREATOR", "")

        meta_robots = os.environ.get("META_ROBOTS", "index,follow")

        return render_template(
            "index.html",
            meta_title=meta_title,
            meta_description=meta_description,
            meta_image_url=meta_image_url,
            canonical_url=canonical_url,
            public_base_url=public_base_url,
            meta_robots=meta_robots,
            meta_site_name=meta_site_name,
            meta_twitter_site=meta_twitter_site,
            meta_twitter_creator=meta_twitter_creator,
        )

    def _ensure_csrf() -> str:
        token = session.get("csrf")
        if not token:
            token = secrets.token_urlsafe(24)
            session["csrf"] = token
        return token

    def _require_admin() -> bool:
        return bool(session.get("is_admin"))

    def _check_csrf(token: str | None) -> bool:
        return bool(token) and token == session.get("csrf")

    def _get_current_week_row(conn) -> Any:
        return conn.execute(
            """
            SELECT id, week_start_date, question_text, question_type, expires_at, is_locked, locked_at, is_current
            FROM weeks
            WHERE is_current = 1
            LIMIT 1
            """
        ).fetchone()

    def _get_last_week_row(conn) -> Any:
        return conn.execute(
            """
            SELECT id, week_start_date, question_text, question_type, expires_at, is_locked, locked_at, is_current
            FROM weeks
            WHERE is_current = 0
            ORDER BY week_start_date DESC
            LIMIT 1
            """
        ).fetchone()

    def _maybe_lock_week(conn, week_row) -> None:
        if not week_row:
            return
        if int(week_row["is_locked"] or 0) == 1:
            return
        expires_at = week_row["expires_at"]
        if _is_expired(expires_at):
            conn.execute(
                "UPDATE weeks SET is_locked = 1, locked_at = ? WHERE id = ?",
                (db.utc_now_iso(), week_row["id"]),
            )
            conn.commit()

    def _get_options(conn, week_id: int) -> list[dict]:
        rows = conn.execute(
            "SELECT id, option_text, sort_order FROM question_options WHERE week_id = ? ORDER BY sort_order ASC, id ASC",
            (week_id,),
        ).fetchall()
        return [{"id": r["id"], "text": r["option_text"]} for r in rows]

    def _get_admin_insights(conn, week_id: int) -> list[str] | None:
        rows = conn.execute(
            "SELECT rank, text FROM insights WHERE week_id = ? AND approved = 1 ORDER BY rank ASC",
            (week_id,),
        ).fetchall()
        if len(rows) >= 3:
            return [rows[0]["text"], rows[1]["text"], rows[2]["text"]]
        return None

    def _get_week_aggregate(conn, week_row) -> dict:
        week_id = int(week_row["id"])
        
        # Check for archive first if not current.
        # Week row should have 'is_current'. Only rely on file if NOT current.
        try:
            is_current = bool(dict(week_row).get("is_current", 0))
        except Exception:
            # Fallback if row conversion fails
            is_current = False

        if not is_current:
             data_dir = Path(os.path.join(os.path.dirname(__file__), "data"))
             file_path = data_dir / f"week_{week_id}.json"
             if file_path.exists():
                 try:
                     with open(file_path, "r", encoding="utf-8") as f:
                         data = json.load(f)
                         return data.get("aggregates", {})
                 except Exception:
                     pass

        qtype = (week_row["question_type"] or "free_text").strip()

        if qtype == "multiple_choice":
            options = _get_options(conn, week_id)
            # Count by option id
            counts = {
                opt["id"]: 0
                for opt in options
            }
            total = 0
            rows = conn.execute(
                "SELECT choice_option_id FROM responses WHERE week_id = ?",
                (week_id,),
            ).fetchall()
            for r in rows:
                oid = r["choice_option_id"]
                if oid in counts:
                    counts[oid] += 1
                    total += 1

            theme_rows = []
            for opt in options:
                c = counts.get(opt["id"], 0)
                pct = (c / total * 100.0) if total else 0.0
                theme_rows.append({"label": opt["text"], "count": c, "percent": pct, "option_id": opt["id"]})

            theme_rows.sort(key=lambda x: x["count"], reverse=True)
            auto_insights = []
            for t in theme_rows[:3]:
                if total == 0:
                    break
                auto_insights.append(f"{round(t['percent'])}% chose “{t['label']}”.")

            return {
                "total_responses": total,
                "theme_rows": theme_rows,
                "top_insights": _get_admin_insights(conn, week_id) or auto_insights,
                "word_frequencies": [],
                "question_type": qtype,
                "options": options,
            }

        if qtype == "scale_1_5":
            total = 0
            counts = {i: 0 for i in range(1, 6)}
            rows = conn.execute(
                "SELECT scale_value FROM responses WHERE week_id = ?",
                (week_id,),
            ).fetchall()
            for r in rows:
                v = r["scale_value"]
                if v in counts:
                    counts[v] += 1
                    total += 1

            theme_rows = []
            for v in range(1, 6):
                c = counts[v]
                pct = (c / total * 100.0) if total else 0.0
                theme_rows.append({"label": str(v), "count": c, "percent": pct, "scale_value": v})

            theme_rows.sort(key=lambda x: x["scale_value"])
            auto_insights = []
            if total:
                mode = max(theme_rows, key=lambda x: x["count"])
                auto_insights.append(f"Most responses clustered at {mode['label']} (about {round(mode['percent'])}%).")
                avg = sum(v * counts[v] for v in range(1, 6)) / total
                auto_insights.append(f"Average rating is {avg:.1f} out of 5.")

            return {
                "total_responses": total,
                "theme_rows": theme_rows,
                "top_insights": _get_admin_insights(conn, week_id) or auto_insights,
                "word_frequencies": [],
                "question_type": qtype,
                "options": [],
            }

        # Default: free text
        rows = conn.execute(
            "SELECT response_text FROM responses WHERE week_id = ?",
            (week_id,),
        ).fetchall()
        texts = [r["response_text"] for r in rows]
        agg = aggregate_responses(texts)
        auto_insights = agg["top_insights"]
        return {
            "total_responses": agg["total"],
            "theme_rows": [
                {"label": t["label"], "count": t["count"], "percent": t["percent"]}
                for t in agg["themes"]
            ],
            "top_insights": _get_admin_insights(conn, week_id) or auto_insights,
            "word_frequencies": agg["word_frequencies"],
            "question_type": "free_text",
            "options": [],
        }

    @app.get("/api/home")
    def api_home():
        target_lang = request.args.get("lang", "en")
        with db.connect() as conn:
            current = _get_current_week_row(conn)
            _maybe_lock_week(conn, current)
            last = _get_last_week_row(conn)

            def has_submitted(week_id: int) -> bool:
                row = conn.execute(
                    "SELECT 1 FROM responses WHERE week_id = ? AND sid = ? LIMIT 1",
                    (week_id, g.oq_sid),
                ).fetchone()
                return bool(row)

            last_payload = None
            if last:
                last_agg = _get_week_aggregate(conn, last)
                last_payload = {
                    "week_label": label_for_week_start(last["week_start_date"]),
                    "week_start_date": last["week_start_date"],
                    "question_text": last["question_text"],
                    "top_insights": last_agg["top_insights"],
                }

            # Expose current question, but not current aggregated results until the client submits.
            current_opts = _get_options(conn, int(current["id"])) if (current["question_type"] == "multiple_choice") else []
            # Translate options if present
            translated_opts = []
            for opt in current_opts:
                translated_opts.append({
                    "id": opt["id"],
                    "week_id": opt["week_id"],
                    "option_text": _translate_text(opt["option_text"], target_lang)
                })

            current_payload = {
                "week_label": label_for_week_start(current["week_start_date"]),
                "week_start_date": current["week_start_date"],
                "question_text": _translate_text(current["question_text"], target_lang),
                "question_type": (current["question_type"] or "free_text"),
                "expires_at": current["expires_at"],
                "is_locked": bool(int(current["is_locked"] or 0)),
                "options": translated_opts,
                "can_view_results": has_submitted(int(current["id"])),
            }

            resp = make_response(jsonify({"current": current_payload, "last_week": last_payload}))
            return _maybe_set_sid_cookie(resp)

    @app.get("/api/results/current")
    def api_results_current():
        with db.connect() as conn:
            current = _get_current_week_row(conn)
            _maybe_lock_week(conn, current)

            row = conn.execute(
                "SELECT 1 FROM responses WHERE week_id = ? AND sid = ? LIMIT 1",
                (current["id"], g.oq_sid),
            ).fetchone()
            if not row:
                resp = make_response(jsonify({"error": "Submit an answer to view results."}), 403)
                return _maybe_set_sid_cookie(resp)

            agg = _get_week_aggregate(conn, current)

            def _demographics(week_id: int) -> dict[str, Any]:
                total = conn.execute(
                    "SELECT COUNT(*) AS c FROM responses WHERE week_id = ?",
                    (week_id,),
                ).fetchone()["c"]

                def top_list(field: str, limit: int = 8) -> list[dict[str, Any]]:
                    rows = conn.execute(
                        f"SELECT {field} AS v, COUNT(*) AS c FROM responses WHERE week_id = ? AND {field} IS NOT NULL AND TRIM({field}) != '' GROUP BY {field} ORDER BY c DESC, v ASC LIMIT ?",
                        (week_id, limit),
                    ).fetchall()
                    out: list[dict[str, Any]] = []
                    for r in rows:
                        out.append({"label": r["v"], "count": r["c"], "percent": (r["c"] / total * 100.0) if total else 0.0})
                    return out

                gender_rows = conn.execute(
                    """
                    SELECT gender AS v, COUNT(*) AS c
                    FROM responses
                    WHERE week_id = ? AND gender IS NOT NULL AND TRIM(gender) != ''
                    GROUP BY gender
                    ORDER BY c DESC, v ASC
                    """,
                    (week_id,),
                ).fetchall()
                gender = [
                    {"label": r["v"], "count": r["c"], "percent": (r["c"] / total * 100.0) if total else 0.0}
                    for r in gender_rows
                ]

                age_rows = conn.execute(
                    "SELECT age FROM responses WHERE week_id = ? AND age IS NOT NULL",
                    (week_id,),
                ).fetchall()
                buckets = {
                    "<18": 0,
                    "18–24": 0,
                    "25–34": 0,
                    "35–44": 0,
                    "45–54": 0,
                    "55–64": 0,
                    "65+": 0,
                }
                for r in age_rows:
                    a = r["age"]
                    try:
                        a = int(a)
                    except Exception:
                        continue
                    if a < 18:
                        buckets["<18"] += 1
                    elif a <= 24:
                        buckets["18–24"] += 1
                    elif a <= 34:
                        buckets["25–34"] += 1
                    elif a <= 44:
                        buckets["35–44"] += 1
                    elif a <= 54:
                        buckets["45–54"] += 1
                    elif a <= 64:
                        buckets["55–64"] += 1
                    else:
                        buckets["65+"] += 1

                age = [
                    {"label": k, "count": v, "percent": (v / total * 100.0) if total else 0.0}
                    for k, v in buckets.items()
                    if v
                ]

                return {
                    "total": total,
                    "countries": top_list("country"),
                    "cities": top_list("city"),
                    "gender": gender,
                    "age_buckets": age,
                }
            resp = make_response(jsonify({
                "week_label": label_for_week_start(current["week_start_date"]),
                "question_text": current["question_text"],
                "question_type": agg["question_type"],
                "total_responses": agg["total_responses"],
                "theme_rows": agg["theme_rows"],
                "top_insights": agg["top_insights"],
                "word_frequencies": agg["word_frequencies"],
                "demographics": _demographics(int(current["id"])),
            }))
            return _maybe_set_sid_cookie(resp)

    @app.post("/api/responses")
    def api_submit_response():
        data = request.get_json(force=True, silent=True) or {}
        response_text = (data.get("response_text") or "").strip()
        option_id = data.get("option_id")
        scale_value = data.get("scale_value")
        country = (data.get("country") or "").strip() or None
        city = (data.get("city") or "").strip() or None
        gender = (data.get("gender") or "").strip() or None
        age_raw = data.get("age")
        age: int | None = None

        if age_raw not in (None, ""):
            try:
                age = int(age_raw)
            except Exception:
                return jsonify({"error": "Age must be a number."}), 400
            if age < 0 or age > 125:
                return jsonify({"error": "Age looks invalid."}), 400

        if country and len(country) > 80:
            return jsonify({"error": "Country is too long."}), 400

        if city and len(city) > 80:
            return jsonify({"error": "City is too long."}), 400

        if gender and len(gender) > 40:
            return jsonify({"error": "Gender is too long."}), 400

        with db.connect() as conn:
            current = _get_current_week_row(conn)
            _maybe_lock_week(conn, current)

            if bool(int(current["is_locked"] or 0)):
                resp = make_response(jsonify({"error": "This question is locked."}), 423)
                return _maybe_set_sid_cookie(resp)

            # Ensure expires_at exists for older rows.
            if not current["expires_at"]:
                conn.execute(
                    "UPDATE weeks SET expires_at = ? WHERE id = ?",
                    (week_expires_at_iso(current["week_start_date"]), current["id"]),
                )
                conn.commit()

            # Duplicate prevention: one submission per browser per week.
            exists = conn.execute(
                "SELECT 1 FROM responses WHERE week_id = ? AND sid = ? LIMIT 1",
                (current["id"], g.oq_sid),
            ).fetchone()
            if exists:
                resp = make_response(jsonify({"error": "You already submitted for this week."}), 409)
                return _maybe_set_sid_cookie(resp)

            # Rate limit: basic, best-effort (no accounts)
            now_dt = datetime.now(timezone.utc).replace(microsecond=0)
            hour_ago = (now_dt - timedelta(hours=1)).isoformat()
            minute_ago = (now_dt - timedelta(minutes=1)).isoformat()

            ip_hour = conn.execute(
                "SELECT COUNT(*) AS c FROM responses WHERE ip_hash = ? AND created_at >= ?",
                (g.ip_hash, hour_ago),
            ).fetchone()["c"]
            if ip_hour >= 25:
                resp = make_response(jsonify({"error": "Too many submissions. Try later."}), 429)
                return _maybe_set_sid_cookie(resp)

            sid_minute = conn.execute(
                "SELECT COUNT(*) AS c FROM responses WHERE sid = ? AND created_at >= ?",
                (g.oq_sid, minute_ago),
            ).fetchone()["c"]
            if sid_minute >= 1:
                resp = make_response(jsonify({"error": "Slow down a bit and try again."}), 429)
                return _maybe_set_sid_cookie(resp)

            qtype = (current["question_type"] or "free_text").strip()

            # Validate + normalize payload by question type
            insert_text = None
            choice_option_id = None
            scale_int = None

            if qtype == "multiple_choice":
                try:
                    oid = int(option_id)
                except Exception:
                    resp = make_response(jsonify({"error": "Select one option."}), 400)
                    return _maybe_set_sid_cookie(resp)

                opt = conn.execute(
                    "SELECT id, option_text FROM question_options WHERE week_id = ? AND id = ? LIMIT 1",
                    (current["id"], oid),
                ).fetchone()
                if not opt:
                    resp = make_response(jsonify({"error": "Invalid option."}), 400)
                    return _maybe_set_sid_cookie(resp)

                insert_text = opt["option_text"]
                choice_option_id = int(opt["id"])

            elif qtype == "scale_1_5":
                try:
                    scale_int = int(scale_value)
                except Exception:
                    resp = make_response(jsonify({"error": "Select a rating (1–5)."}), 400)
                    return _maybe_set_sid_cookie(resp)

                if scale_int < 1 or scale_int > 5:
                    resp = make_response(jsonify({"error": "Rating must be 1–5."}), 400)
                    return _maybe_set_sid_cookie(resp)

                insert_text = str(scale_int)

            else:
                # free_text
                if len(response_text) < 3:
                    resp = make_response(jsonify({"error": "Response is too short."}), 400)
                    return _maybe_set_sid_cookie(resp)
                if len(response_text) > 280:
                    resp = make_response(jsonify({"error": "Response is too long."}), 400)
                    return _maybe_set_sid_cookie(resp)
                insert_text = response_text

            # Store response (still anonymous)
            conn.execute(
                """
                INSERT INTO responses (week_id, response_text, choice_option_id, scale_value, country, city, age, gender, sid, ip_hash, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (current["id"], insert_text, choice_option_id, scale_int, country, city, age, gender, g.oq_sid, g.ip_hash, db.utc_now_iso()),
            )
            conn.commit()

            # Compute feedback based on aggregated results
            agg = _get_week_aggregate(conn, current)

            feedback: dict[str, Any] = {"match_percent": None, "most_users_label": None}
            majority_position = None

            if qtype == "multiple_choice":
                # Find the theme row for the chosen option
                chosen = None
                for t in agg["theme_rows"]:
                    if t.get("option_id") == choice_option_id:
                        chosen = t
                        break
                most = max(agg["theme_rows"], key=lambda x: x["count"]) if agg["theme_rows"] else None
                feedback = {
                    "match_percent": (chosen["percent"] if chosen else None),
                    "most_users_label": (most["label"] if most else None),
                    "matched_label": (chosen["label"] if chosen else None),
                }
                if chosen and most:
                    majority_position = bool(chosen["label"] == most["label"] and most["percent"] >= 50.0)

            elif qtype == "scale_1_5":
                chosen = None
                for t in agg["theme_rows"]:
                    if t.get("scale_value") == scale_int:
                        chosen = t
                        break
                most = max(agg["theme_rows"], key=lambda x: x["count"]) if agg["theme_rows"] else None
                feedback = {
                    "match_percent": (chosen["percent"] if chosen else None),
                    "most_users_label": (most["label"] if most else None),
                    "matched_label": (chosen["label"] if chosen else None),
                }
                if chosen and most:
                    majority_position = bool(chosen["label"] == most["label"] and most["percent"] >= 50.0)

            else:
                feedback = where_you_stand(insert_text, agg["theme_rows"])
                # Majority if the matched theme is also the top theme and >=50%.
                most = max(agg["theme_rows"], key=lambda x: x["count"]) if agg["theme_rows"] else None
                if feedback.get("matched_label") and most:
                    majority_position = bool(
                        feedback.get("matched_label") == most.get("label") and (most.get("percent") or 0) >= 50.0
                    )

        resp = make_response(
            jsonify(
                {
                    "ok": True,
                    "where_you_stand": {
                        **feedback,
                        "majority_position": majority_position,
                    },
                    "results_unlocked": True,
                }
            )
        )
        return _maybe_set_sid_cookie(resp)

    @app.post("/api/question-suggestions")
    def api_question_suggestions():
        data = request.get_json(force=True, silent=True) or {}
        suggestion_text = (data.get("suggestion_text") or "").strip()
        suggested_type = (data.get("suggested_type") or "").strip() or None
        suggested_options_text = (data.get("suggested_options_text") or "").strip() or None

        if not suggestion_text or len(suggestion_text) < 8:
            return jsonify({"error": "Please write a slightly longer question idea."}), 400
        if len(suggestion_text) > 240:
            return jsonify({"error": "Suggestion is too long."}), 400
        if suggested_type and suggested_type not in {"free_text", "multiple_choice", "scale_1_5"}:
            return jsonify({"error": "Invalid question type."}), 400
        if suggested_options_text and len(suggested_options_text) > 800:
            return jsonify({"error": "Options are too long."}), 400

        with db.connect() as conn:
            conn.execute(
                """
                INSERT INTO question_suggestions (suggestion_text, suggested_type, suggested_options_text, sid, ip_hash, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (suggestion_text, suggested_type, suggested_options_text, g.oq_sid, g.ip_hash, db.utc_now_iso()),
            )
            # Also store in user_ideas as kind='question' so there's a unified ideas table.
            conn.execute(
                """
                INSERT INTO user_ideas (idea_text, kind, sid, ip_hash, created_at, is_reviewed)
                VALUES (?, 'question', ?, ?, ?, 0)
                """,
                (suggestion_text, g.oq_sid, g.ip_hash, db.utc_now_iso()),
            )
            conn.commit()

        resp = make_response(jsonify({"ok": True}))
        return _maybe_set_sid_cookie(resp)

    @app.post("/api/user-ideas")
    def api_user_ideas():
        data = request.get_json(force=True, silent=True) or {}
        idea_text = (data.get("idea_text") or "").strip()
        kind = (data.get("kind") or "").strip() or None

        if not idea_text or len(idea_text) < 8:
            return jsonify({"error": "Please write a slightly longer idea."}), 400
        if len(idea_text) > 600:
            return jsonify({"error": "Idea is too long."}), 400
        if kind and len(kind) > 40:
            return jsonify({"error": "Invalid kind."}), 400

        with db.connect() as conn:
            conn.execute(
                """
                INSERT INTO user_ideas (idea_text, kind, sid, ip_hash, created_at, is_reviewed)
                VALUES (?, ?, ?, ?, ?, 0)
                """,
                (idea_text, kind, g.oq_sid, g.ip_hash, db.utc_now_iso()),
            )
            conn.commit()

        resp = make_response(jsonify({"ok": True}))
        return _maybe_set_sid_cookie(resp)

    @app.post("/api/subscribe")
    def api_subscribe():
        data = request.get_json(force=True, silent=True) or {}
        email = (data.get("email") or "").strip().lower()
        phone = (data.get("phone") or "").strip()

        if not email and not phone:
            return jsonify({"error": "Provide email or phone."}), 400

        with db.connect() as conn:
            # Try to insert as one record if both provided
            success = False
            if email and phone:
                try:
                    conn.execute(
                        "INSERT INTO subscriptions (email, phone, created_at) VALUES (?, ?, ?)",
                        (email, phone, db.utc_now_iso()),
                    )
                    success = True
                except Exception:
                    # fallback to individual
                    pass
            
            if not success:
                if email:
                    if "@" not in email or len(email) > 254:
                        pass # Ignore invalid email format for now or return error? logic above was stricter.
                             # Keeping strictness:
                    elif "@" in email and len(email) <= 254:
                        try:
                            conn.execute(
                                "INSERT INTO subscriptions (email, created_at) VALUES (?, ?)",
                                (email, db.utc_now_iso()),
                            )
                        except Exception:
                            pass
                
                if phone:
                    # Basic validation
                    clean_phone = "".join(filter(str.isdigit, phone))
                    if len(clean_phone) >= 7:
                        try:
                            conn.execute(
                                "INSERT INTO subscriptions (phone, created_at) VALUES (?, ?)",
                                (phone, db.utc_now_iso()),
                            )
                        except Exception:
                            pass

            conn.commit()

        resp = make_response(jsonify({"ok": True}))
        return _maybe_set_sid_cookie(resp)

    @app.get("/api/vapid-public-key")
    def api_vapid_public_key():
        # In production, set VAPID_PUBLIC_KEY env var
        # This is a sample VAPID public key for development/demo
        # To generate new keys: npx web-push generate-vapid-keys
        pub_key = os.environ.get("VAPID_PUBLIC_KEY", "BJOH-yGvdb6FfB7Nxs7G6jH9y4jJ6PZ7_Y8z5z8yX1w2v3u4t5s6r7q8p9o0n1m2l3k4j5i6h7g8f9e0d") 
        return jsonify({"publicKey": pub_key})

    @app.post("/api/subscribe-push")
    def api_subscribe_push():
        data = request.get_json(force=True, silent=True) or {}
        subscription = data.get("subscription")
        
        if not subscription or not subscription.get("endpoint"):
            return jsonify({"error": "Invalid subscription."}), 400

        endpoint = subscription.get("endpoint")
        keys = subscription.get("keys", {})
        p256dh = keys.get("p256dh")
        auth = keys.get("auth")

        if not p256dh or not auth:
            return jsonify({"error": "Invalid keys."}), 400

        with db.connect() as conn:
            try:
                conn.execute(
                    "INSERT INTO push_subscriptions (endpoint, p256dh, auth, created_at) VALUES (?, ?, ?, ?)",
                    (endpoint, p256dh, auth, db.utc_now_iso()),
                )
                conn.commit()
            except Exception:
                # likely duplicate endpoint
                pass

        return jsonify({"ok": True})


    # -----------------
    # Admin pages/login
    # -----------------
    @app.get("/admin")
    def admin_login_page():
        if _require_admin():
            return redirect(url_for("admin_dashboard"))
        csrf = _ensure_csrf()
        return render_template("admin/login.html", csrf=csrf, error=None)

    @app.post("/admin/login")
    def admin_login_post():
        csrf = _ensure_csrf()
        if not _check_csrf(request.form.get("csrf")):
            return render_template("admin/login.html", csrf=csrf, error="Invalid session. Refresh and try again."), 400

        password = (request.form.get("password") or "").strip()
        expected = os.environ.get("ADMIN_PASSWORD", "")
        if not expected:
            return render_template(
                "admin/login.html",
                csrf=csrf,
                error="Server is missing ADMIN_PASSWORD. Set it and restart.",
            ), 500

        # Constant-time compare
        if not secrets.compare_digest(password, expected):
            return render_template("admin/login.html", csrf=csrf, error="Wrong password."), 401

        session["is_admin"] = True
        _ensure_csrf()
        return redirect(url_for("admin_dashboard"))

    @app.post("/admin/logout")
    def admin_logout():
        if not _check_csrf(request.form.get("csrf")):
            return jsonify({"error": "Invalid session."}), 400
        session.clear()
        return redirect(url_for("admin_login_page"))

    def _render_admin_dashboard(
        *,
        message: str | None,
        error: str | None,
        suggested_question: str | None,
        suggested_question_type: str | None,
        suggested_options_text: str | None,
        selected_suggestion_id: int | None,
        selected_pool_id: int | None,
    ):
        csrf = _ensure_csrf()


        with db.connect() as conn:
            current = _get_current_week_row(conn)
            _maybe_lock_week(conn, current)
            current_agg = _get_week_aggregate(conn, current)
            total_subs = conn.execute("SELECT COUNT(*) AS c FROM subscriptions").fetchone()["c"]

            # New Stats
            dashboard_stats = db.get_dashboard_stats()
            recent_limit = request.args.get("limit", 50, type=int)
            recent_responses = db.get_recent_responses(recent_limit)
            
            current_options = _get_options(conn, int(current["id"])) if (current["question_type"] == "multiple_choice") else []
            current_options_text = "\n".join([o["text"] for o in current_options])

            # Insights: show saved/admin-approved if present, otherwise show auto-generated as guidance.
            saved_rows = conn.execute(
                "SELECT rank, text FROM insights WHERE week_id = ? ORDER BY rank ASC",
                (current["id"],),
            ).fetchall()
            saved_by_rank = {int(r["rank"]): r["text"] for r in saved_rows}
            auto_top = current_agg["top_insights"]
            insight_1 = saved_by_rank.get(1) or (auto_top[0] if len(auto_top) > 0 else "")
            insight_2 = saved_by_rank.get(2) or (auto_top[1] if len(auto_top) > 1 else "")
            insight_3 = saved_by_rank.get(3) or (auto_top[2] if len(auto_top) > 2 else "")

            # Weekly archive + analytics
            weeks = conn.execute(
                """
                SELECT w.id, w.week_start_date, w.question_text, w.question_type, w.is_current, w.is_locked,
                       COALESCE(w.archived_response_count, (SELECT COUNT(*) FROM responses r WHERE r.week_id = w.id)) AS response_count
                FROM weeks w
                ORDER BY w.week_start_date DESC
                LIMIT 12
                """
            ).fetchall()

            trend = conn.execute(
                """
                SELECT w.week_start_date AS week_start_date,
                       COALESCE(w.archived_response_count, COUNT(r.id)) AS response_count
                FROM weeks w
                LEFT JOIN responses r ON r.week_id = w.id
                GROUP BY w.id
                ORDER BY w.week_start_date DESC
                LIMIT 12
                """
            ).fetchall()

            suggestions = conn.execute(
                """
                SELECT id, suggestion_text, suggested_type, suggested_options_text, created_at, is_reviewed, is_used
                FROM question_suggestions
                ORDER BY created_at DESC
                LIMIT 30
                """
            ).fetchall()

            pool_items = conn.execute(
                """
                SELECT id, question_text, question_type, options_text, created_at
                FROM question_pool
                WHERE is_active = 1
                ORDER BY created_at ASC, id ASC
                LIMIT 80
                """
            ).fetchall()

            used_questions = conn.execute(
                """
                SELECT id, used_week_start_date, question_text, question_type
                FROM used_questions
                ORDER BY used_week_start_date DESC, id DESC
                LIMIT 40
                """
            ).fetchall()

            user_ideas = conn.execute(
                """
                SELECT id, kind, idea_text, created_at, is_reviewed
                FROM user_ideas
                WHERE COALESCE(kind, '') <> 'question'
                ORDER BY created_at DESC, id DESC
                LIMIT 40
                """
            ).fetchall()

        return render_template(
            "admin/dashboard.html",
            csrf=csrf,
            current_question=current["question_text"],
            current_week_label=label_for_week_start(current["week_start_date"]),
            current_question_type=(current["question_type"] or "free_text"),
            current_is_locked=bool(int(current["is_locked"] or 0)),
            current_expires_at=current["expires_at"],
            current_options_text=current_options_text,
            suggested_question=suggested_question or "What’s one habit you want to build this year?",
            suggested_question_type=suggested_question_type,
            suggested_options_text=suggested_options_text,
            selected_suggestion_id=selected_suggestion_id,
            selected_pool_id=selected_pool_id,

            total_responses=current_agg["total_responses"],
            total_subscriptions=total_subs,
            dashboard_stats=dashboard_stats,
            recent_responses=recent_responses,
            recent_limit=recent_limit,
            message=message,
            error=error,
            insight_1=insight_1,
            insight_2=insight_2,
            insight_3=insight_3,
            weeks=weeks,
            trend=trend,
            suggestions=suggestions,
            pool_items=pool_items,
            used_questions=used_questions,
            user_ideas=user_ideas,
        )

    @app.post("/admin/insights")
    def admin_insights_save():
        if not _require_admin():
            return redirect(url_for("admin_login_page"))
        if not _check_csrf(request.form.get("csrf")):
            return redirect(url_for("admin_login_page"))

        with db.connect() as conn:
            current = _get_current_week_row(conn)
            week_id = int(current["id"])

            i1 = (request.form.get("insight_1") or "").strip()
            i2 = (request.form.get("insight_2") or "").strip()
            i3 = (request.form.get("insight_3") or "").strip()

            if not (i1 and i2 and i3):
                return _render_admin_dashboard(
                    message=None,
                    error="Please fill all 3 insights.",
                    suggested_question=None,
                    suggested_question_type=None,
                    suggested_options_text=None,
                    selected_suggestion_id=None,
                    selected_pool_id=None,
                ), 400

            now = db.utc_now_iso()
            for rank, text in [(1, i1), (2, i2), (3, i3)]:
                conn.execute(
                    """
                    INSERT INTO insights (week_id, rank, text, approved, updated_at, created_at)
                    VALUES (?, ?, ?, 1, ?, ?)
                    ON CONFLICT(week_id, rank) DO UPDATE SET
                        text = excluded.text,
                        approved = 1,
                        updated_at = excluded.updated_at
                    """,
                    (week_id, rank, text, now, now),
                )
            conn.commit()

        return redirect(url_for("admin_dashboard", ok="1", rolled="0"))

    @app.get("/admin/dashboard")
    def admin_dashboard():
        if not _require_admin():
            return redirect(url_for("admin_login_page"))

        ok = request.args.get("ok")
        rolled = request.args.get("rolled")
        message = None
        if ok == "1":
            message = "Published. (New week rolled over.)" if rolled == "1" else "Updated this week’s question."

        suggest_id_raw = request.args.get("suggest_id")
        suggest_id = None
        if suggest_id_raw:
            try:
                suggest_id = int(suggest_id_raw)
            except Exception:
                suggest_id = None

        suggested_question = None
        suggested_question_type = None
        suggested_options_text = None
        pool_id_raw = request.args.get("pool_id")
        pool_id: int | None = None
        if pool_id_raw:
            try:
                pool_id = int(pool_id_raw)
            except Exception:
                pool_id = None

        if suggest_id:
            with db.connect() as conn:
                row = conn.execute(
                    "SELECT suggestion_text, suggested_type, suggested_options_text FROM question_suggestions WHERE id = ? LIMIT 1",
                    (suggest_id,),
                ).fetchone()
                if row:
                    suggested_question = row["suggestion_text"]
                    suggested_question_type = row["suggested_type"]
                    suggested_options_text = row["suggested_options_text"]
                    conn.execute(
                        "UPDATE question_suggestions SET is_reviewed = 1 WHERE id = ?",
                        (suggest_id,),
                    )
                    conn.commit()

        if pool_id:
            with db.connect() as conn:
                row = conn.execute(
                    "SELECT question_text, question_type, options_text FROM question_pool WHERE id = ? LIMIT 1",
                    (pool_id,),
                ).fetchone()
                if row:
                    suggested_question = row["question_text"]
                    suggested_question_type = row["question_type"]
                    suggested_options_text = row["options_text"]

        return _render_admin_dashboard(
            message=message,
            error=None,
            suggested_question=suggested_question,
            suggested_question_type=suggested_question_type,
            suggested_options_text=suggested_options_text,
            selected_suggestion_id=suggest_id,
            selected_pool_id=pool_id,
        )

    @app.post("/admin/week")
    def admin_week_post():
        if not _require_admin():
            return redirect(url_for("admin_login_page"))
        if not _check_csrf(request.form.get("csrf")):
            return redirect(url_for("admin_login_page"))

        question_text = (request.form.get("question_text") or "").strip()
        question_type = (request.form.get("question_type") or "free_text").strip()
        options_raw = (request.form.get("options") or "").strip()
        source_suggestion_id_raw = (request.form.get("source_suggestion_id") or "").strip()
        source_pool_id_raw = (request.form.get("source_pool_id") or "").strip()
        options = [line.strip() for line in options_raw.splitlines() if line.strip()]

        if question_type not in {"free_text", "multiple_choice", "scale_1_5"}:
            question_type = "free_text"
        if len(question_text) < 5:
            return _render_admin_dashboard(
                message=None,
                error="Question is too short.",
                suggested_question=question_text,
                suggested_question_type=question_type,
                suggested_options_text=options_raw,
                selected_suggestion_id=None,
                selected_pool_id=None,
            ), 400
        if len(question_text) > 240:
            return _render_admin_dashboard(
                message=None,
                error="Question is too long.",
                suggested_question=question_text,
                suggested_question_type=question_type,
                suggested_options_text=options_raw,
                selected_suggestion_id=None,
                selected_pool_id=None,
            ), 400

        try:
            rolled, week_id = _roll_or_update_week(question_text, question_type, options)
        except ValueError as e:
            return _render_admin_dashboard(
                message=None,
                error=str(e),
                suggested_question=question_text,
                suggested_question_type=question_type,
                suggested_options_text=options_raw,
                selected_suggestion_id=None,
                selected_pool_id=None,
            ), 400

        # Always track the week’s published question in used_questions.
        with db.connect() as conn:
            _record_used_question(
                conn,
                week_id=int(week_id),
                week_start_date=current_week_start_date(date.today()),
                question_text=question_text,
                question_type=question_type,
                options_text=(options_raw or None) if question_type == "multiple_choice" else None,
                source_pool_id=None,
                source_suggestion_id=None,
            )
            conn.commit()

        if source_suggestion_id_raw:
            try:
                sid_int = int(source_suggestion_id_raw)
            except Exception:
                sid_int = None
            if sid_int:
                with db.connect() as conn:
                    conn.execute(
                        "UPDATE question_suggestions SET is_used = 1, is_reviewed = 1 WHERE id = ?",
                        (sid_int,),
                    )
                    _record_used_question(
                        conn,
                        week_id=int(week_id),
                        week_start_date=current_week_start_date(date.today()),
                        question_text=question_text,
                        question_type=question_type,
                        options_text=(options_raw or None) if question_type == "multiple_choice" else None,
                        source_pool_id=None,
                        source_suggestion_id=int(sid_int),
                    )
                    conn.commit()

        # If published from the pool, remove it from the pool and archive in used_questions.
        pool_id_int: int | None = None
        if source_pool_id_raw:
            try:
                pool_id_int = int(source_pool_id_raw)
            except Exception:
                pool_id_int = None
        if pool_id_int:
            with db.connect() as conn:
                # Capture source row (for options_text) before deleting.
                prow = conn.execute(
                    "SELECT options_text FROM question_pool WHERE id = ? LIMIT 1",
                    (pool_id_int,),
                ).fetchone()
                _record_used_question(
                    conn,
                    week_id=int(week_id),
                    week_start_date=current_week_start_date(date.today()),
                    question_text=question_text,
                    question_type=question_type,
                    options_text=(
                        (prow["options_text"] if prow else (options_raw or None))
                        if question_type == "multiple_choice" else None
                    ),
                    source_pool_id=pool_id_int,
                    source_suggestion_id=None,
                )
                conn.execute("DELETE FROM question_pool WHERE id = ?", (pool_id_int,))
                conn.commit()

        return redirect(url_for("admin_dashboard", ok="1", rolled=("1" if rolled else "0")))

    def _set_options(conn, week_id: int, options: list[str]) -> None:
        conn.execute("DELETE FROM question_options WHERE week_id = ?", (week_id,))
        now = db.utc_now_iso()
        for idx, opt in enumerate([o.strip() for o in options if o.strip()]):
            conn.execute(
                "INSERT INTO question_options (week_id, option_text, sort_order, created_at) VALUES (?, ?, ?, ?)",
                (week_id, opt, idx, now),
            )

    def _archive_week_data(conn, week_row) -> None:
        """Move responses to JSON file and delete from DB to save space."""
        if not week_row:
            return
            
        week_id = week_row["id"]
        
        # 1. Calculate and capture aggregates (insights, stats)
        # We need to ensure we have the aggregated data before deleting raw rows.
        aggregates = _get_week_aggregate(conn, week_row)
        
        # 2. Fetch raw responses for archival
        rows = conn.execute(
            "SELECT * FROM responses WHERE week_id = ?",
            (week_id,),
        ).fetchall()
        
        if not rows:
            # No responses to archive, but we still might want to mark it? 
            # If no responses, no space taken. But let's stay consistent.
            return

        # Convert rows (sqlite3.Row) to dicts
        raw_responses = [dict(r) for r in rows]
        
        archive_data = {
            "week_id": week_id,
            "archived_at": db.utc_now_iso(),
            "aggregates": aggregates,
            "responses": raw_responses
        }
        
        # 3. Save to JSON file
        data_dir = Path(os.path.join(os.path.dirname(__file__), "data"))
        data_dir.mkdir(parents=True, exist_ok=True)
        file_path = data_dir / f"week_{week_id}.json"
        
        try:
            with open(file_path, "w", encoding="utf-8") as f:
                json.dump(archive_data, f, ensure_ascii=False, indent=2)
                
            # 4. Save count to weeks table for efficient stats
            count = len(raw_responses)
            conn.execute(
                "UPDATE weeks SET archived_response_count = ? WHERE id = ?",
                (count, week_id),
            )
            
            # 5. Delete from DB only if save was successful
            conn.execute("DELETE FROM responses WHERE week_id = ?", (week_id,))
            print(f"Archived {count} responses for week {week_id} to {file_path}")
        except Exception as e:
            print(f"Failed to archive week {week_id}: {e}")

    def _roll_or_update_week(question_text: str, question_type: str, options: list[str]) -> tuple[bool, int]:
        """Return (rolled, week_id).

        rolled=True means we created a new week record (new week start).
        rolled=False means we updated the existing current week config (only if text is identical).
        
        New Policy: Any change in question text forces value preservation (archiving old, creating new).
        """
        new_week_start = current_week_start_date(date.today())
        question_type = (question_type or "free_text").strip()
        if question_type not in {"free_text", "multiple_choice", "scale_1_5"}:
            question_type = "free_text"

        with db.connect() as conn:
            current = _get_current_week_row(conn)
            _maybe_lock_week(conn, current)

            # If it's the same week start, AND the question text is the same, just update minor things (like type/options fix).
            # But if the user provides a DIFFERENT question, we treat it as a new "epoch" even if same week date.
            # This fixes the "replacing/overwriting" issue.
            is_same_text = (current["question_text"] == question_text)
            
            if current["week_start_date"] == new_week_start and is_same_text:
                if bool(int(current["is_locked"] or 0)):
                    # Unlocking if it was locked? Or simpler: create new.
                    # But if text is identical, user probably just wants to re-open or fix typo.
                    pass 

                # Update current week question (minor edits)
                if not current["expires_at"]:
                    conn.execute(
                        "UPDATE weeks SET expires_at = ? WHERE id = ?",
                        (week_expires_at_iso(current["week_start_date"]), current["id"]),
                    )

                conn.execute(
                    "UPDATE weeks SET question_type = ? WHERE id = ?",
                    (question_type, current["id"]),
                )
                if question_type == "multiple_choice":
                    _set_options(conn, int(current["id"]), options)
                else:
                    conn.execute("DELETE FROM question_options WHERE week_id = ?", (current["id"],))

                conn.commit()
                return False, int(current["id"])

            # Rollover / New Question:
            # 1. Archive previous data and lock
            _archive_week_data(conn, current)

            conn.execute(
                "UPDATE weeks SET is_current = 0, is_locked = 1, locked_at = ? WHERE id = ?",
                (db.utc_now_iso(), current["id"]),
            )

            # 2. Create new week
            # We don't use RETURNING id for broader compatibility and to avoid potential 500s on older sqlite drivers.
            cursor = conn.execute(
                """
                INSERT INTO weeks (week_start_date, question_text, question_type, expires_at, created_at, is_current)
                VALUES (?, ?, ?, ?, ?, 1)
                """,
                (new_week_start, question_text, question_type, week_expires_at_iso(new_week_start), db.utc_now_iso()),
            )
            
            # Retrieve the new ID
            if cursor.lastrowid:
                new_id = cursor.lastrowid
            else:
                 # FLASK/Python SQLite driver usually sets lastrowid. If not (Postgres), we use RETURNING or fetch.
                 # Assuming SQLite or adapter handles it. If generic adapter doesn't expose lastrowid:
                 new_id_row = conn.execute("SELECT id FROM weeks WHERE is_current = 1 ORDER BY id DESC LIMIT 1").fetchone()
                 new_id = new_id_row["id"]

            if question_type == "multiple_choice":
                _set_options(conn, int(new_id), options)

            conn.commit()
            return True, int(new_id)

    # -----------------
    # Admin API (session)
    # -----------------
    @app.post("/api/admin/week")
    def api_admin_set_week():
        # Admin uses login/session instead of a token.
        if not _require_admin():
            return jsonify({"error": "Unauthorized."}), 401

        # Simple CSRF protection: require header that matches session token.
        if not _check_csrf(request.headers.get("X-CSRF")):
            return jsonify({"error": "Invalid session."}), 400

        data = request.get_json(force=True, silent=True) or {}
        question_text = (data.get("question_text") or "").strip()
        question_type = (data.get("question_type") or "free_text").strip()
        options = data.get("options") or []
        if not isinstance(options, list):
            options = []
        if len(question_text) < 5:
            return jsonify({"error": "Question is too short."}), 400
        if len(question_text) > 240:
            return jsonify({"error": "Question is too long."}), 400

        try:
            rolled, _week_id = _roll_or_update_week(question_text, question_type, [str(o) for o in options])
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
        # Track via used_questions as well (one row per week).
        with db.connect() as conn:
            _record_used_question(
                conn,
                week_id=int(_week_id),
                week_start_date=current_week_start_date(date.today()),
                question_text=question_text,
                question_type=question_type,
                options_text=("\n".join([str(o) for o in options]) or None) if question_type == "multiple_choice" else None,
                source_pool_id=None,
                source_suggestion_id=None,
            )
            conn.commit()
        return jsonify({"ok": True, "rolled": rolled})

    @app.post("/admin/pool/save")
    def admin_pool_save():
        if not _require_admin():
            return redirect(url_for("admin_login_page"))
        if not _check_csrf(request.form.get("csrf")):
            return redirect(url_for("admin_login_page"))

        pool_id_raw = (request.form.get("pool_id") or "").strip()
        question_text = (request.form.get("pool_question_text") or "").strip()
        question_type = (request.form.get("pool_question_type") or "free_text").strip()
        options_text = (request.form.get("pool_options") or "").strip() or None

        if len(question_text) < 5:
            return redirect(url_for("admin_dashboard", ok="0"))
        if len(question_text) > 240:
            return redirect(url_for("admin_dashboard", ok="0"))
        if question_type not in {"free_text", "multiple_choice", "scale_1_5"}:
            question_type = "free_text"
        if options_text and len(options_text) > 800:
            return redirect(url_for("admin_dashboard", ok="0"))

        now = db.utc_now_iso()
        with db.connect() as conn:
            if pool_id_raw:
                try:
                    pool_id = int(pool_id_raw)
                except Exception:
                    pool_id = None
                if pool_id:
                    conn.execute(
                        """
                        UPDATE question_pool
                        SET question_text = ?, question_type = ?, options_text = ?, updated_at = ?
                        WHERE id = ?
                        """,
                        (question_text, question_type, options_text, now, pool_id),
                    )
                    conn.commit()
                    return redirect(url_for("admin_dashboard"))

            conn.execute(
                """
                INSERT INTO question_pool (question_text, question_type, options_text, is_active, created_at, updated_at)
                VALUES (?, ?, ?, 1, ?, ?)
                """,
                (question_text, question_type, options_text, now, now),
            )
            conn.commit()

        return redirect(url_for("admin_dashboard"))

    @app.post("/admin/pool/delete")
    def admin_pool_delete():
        if not _require_admin():
            return redirect(url_for("admin_login_page"))
        if not _check_csrf(request.form.get("csrf")):
            return redirect(url_for("admin_login_page"))

        pool_id_raw = (request.form.get("pool_id") or "").strip()
        try:
            pool_id = int(pool_id_raw)
        except Exception:
            pool_id = None
        if not pool_id:
            return redirect(url_for("admin_dashboard"))

        with db.connect() as conn:
            conn.execute("DELETE FROM question_pool WHERE id = ?", (pool_id,))
            conn.commit()
        return redirect(url_for("admin_dashboard"))

    @app.get("/robots.txt")
    def robots_txt():
        content = "User-agent: *\nAllow: /\n\nSitemap: /sitemap.xml"
        return make_response(content, 200, {"Content-Type": "text/plain"})

    @app.get("/sitemap.xml")
    def sitemap_xml():
        public_base_url = (os.environ.get("PUBLIC_BASE_URL") or request.url_root or "").rstrip("/")
        # Ideally, we would list all past weeks here too if we had public archive pages.
        # For now, just home.
        xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
  <url>
    <loc>{public_base_url}/</loc>
    <changefreq>daily</changefreq>
    <priority>1.0</priority>
  </url>
</urlset>"""
        return make_response(xml, 200, {"Content-Type": "application/xml"})

    
    return app

app = create_app()

if __name__ == "__main__":
    # Allow running via `python backend/app.py`
    app = create_app()
    app.run(host="127.0.0.1", port=int(os.environ.get("PORT", "5000")), debug=True)
