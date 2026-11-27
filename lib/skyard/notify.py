# skyard: notify - Notifications: signed webhooks to Hermes.
# Part of the skyard CLI: bin/skyard loads lib/skyard/*.py in order into one namespace,
# so every part sees everything defined in the parts before it (and, at run time, after it).

# --- Notifications -----------------------------------------------------------

RUN_FIELDS = ("run", "project", "session", "branch", "status", "ahead", "task", "message", "pr_url", "cost",
              "warning", "started", "ended")


def run_payload(rec):
    task = (rec.get("prompt") or "").strip()
    return {"event": "run_finished", "run": rec["run"], "project": rec["project"],
            "session": rec["session"], "branch": rec["branch"], "status": rec["status"],
            "ahead": rec["ahead"] or 0, "task": task[:500], "message": rec["message"] or "",
            "pr_url": rec.get("pr_url") or "", "cost": fmt_cost(rec.get("usage")),
            "warning": rec.get("warning") or "",
            "started": rec["started"], "ended": rec["ended"]}


def notify_routes(cfg):
    """Webhook routes from [notify.runs] and [notify.deploys] -> {"runs": {...}, "deploys": {...}}.
    Deploy events go to the runs route when there is no [notify.deploys].
    The flat keys of 0.7 and earlier (url, secret_file, deploy_url, deploy_secret_file) still work."""
    n = cfg.get("notify") or {}
    routes = {}
    for name, old_url, old_secret in (("runs", "url", "secret_file"),
                                      ("deploys", "deploy_url", "deploy_secret_file"),
                                      ("approvals", None, None)):
        r = n.get(name) if isinstance(n.get(name), dict) else {}
        url = r.get("url") or (n.get(old_url) if old_url else None)
        if url:
            routes[name] = {"url": url, "secret_file": r.get("secret_file") or (n.get(old_secret, "") if old_secret else ""),
                            "where": f"notify.{name}" if r.get("url") else "notify (old flat keys)"}
    return routes


def notify(cfg, payload, kind="run"):
    """POST a signed event to the configured webhook. Returns (ok, info), or (None, None) if off."""
    routes = notify_routes(cfg)
    route = routes.get({"deploy": "deploys", "approval": "approvals"}.get(kind, "")) or routes.get("runs")
    if not route:
        return None, None
    url = route["url"]
    try:
        with open(route["secret_file"], encoding="utf-8") as f:
            secret = f.read().strip()
    except OSError as e:
        return False, f"cannot read the secret_file of {route['where']}: {e}"
    if route is routes.get("runs"):
        # Hermes leaves a {field} the payload lacks as it is: give other events going to the
        # runs route (reviews, approvals) every field its template may use.
        payload = {**dict.fromkeys(RUN_FIELDS, ""), **payload}
    body = json.dumps(payload, ensure_ascii=False).encode()
    ts = str(int(time.time()))
    sig = hmac.new(secret.encode(), ts.encode() + b"." + body, hashlib.sha256).hexdigest()
    req = urllib.request.Request(url, data=body, method="POST", headers={
        "Content-Type": "application/json",
        "X-Webhook-Timestamp": ts,
        "X-Webhook-Signature-V2": sig,
    })
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return True, f"HTTP {r.status}"
    except urllib.error.HTTPError as e:
        return False, f"HTTP {e.code}: {e.read()[:300].decode(errors='replace')}"
    except (urllib.error.URLError, OSError) as e:
        return False, str(e)
