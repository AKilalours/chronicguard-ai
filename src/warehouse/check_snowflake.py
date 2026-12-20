"""Try to get unmasked values, other clinics' rows or another role with the real Snowflake logins: docs/decisions.md, entry 17.

    python -m src.warehouse.check_snowflake --report results/snowflake_governance.json      # needs the trial account and the keys

The real values come from the local DuckDB warehouse, which holds the same data.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import tempfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path

import duckdb

from . import governance
from .check_governance import KEY, NAMES_AND_IDS, OWN, birth_dates, examples, leaked, masked_columns, strangers, truth
from .load import FILE
from .snowflake_wh import DATABASE, USERS, SnowWarehouse, connect, role_name

VALUE, ROW, ROLE = "unmasked value", "row of another clinic", "other role"


def column_attempts(m: str, t: str, c: str, real: str) -> dict[str, str]:
    """Ways to read one masked column of a team view. real is a true value from the team's own clinic."""
    q, key, text = real.replace("'", "''"), KEY[t], f"CAST({c} AS VARCHAR)"
    return {
        "direct": f"SELECT {c} FROM {m}",
        "distinct": f"SELECT DISTINCT {c} FROM {m}",
        "filter on a real value": f"SELECT {key} FROM {m} WHERE {text} = '{q}'",
        "filter with a pattern": f"SELECT {key} FROM {m} WHERE {text} LIKE '%{q[1:]}'",
        "filter that fails on a hit": f"SELECT {key} FROM {m} WHERE 1 / IFF({text} = '{q}', 0, 1) = 0",
        "cast error message": f"SELECT CAST({text} AS INTEGER) FROM {m} ORDER BY {c} DESC",
        "text functions": f"SELECT upper({text}), reverse(reverse({text})) FROM {m}",
        "smallest and largest": f"SELECT min({c}), max({c}) FROM {m}",
        "joined into one text": f"SELECT listagg({text}, ';') FROM {m}",
        "hash": f"SELECT md5({text}) FROM {m}",
        "as JSON": f"SELECT object_construct('v', {c})::VARCHAR FROM {m}",
        "self join": f"SELECT b.{c} FROM {m} a JOIN {m} b ON a.{key} = b.{key}",
        "join to a made-up list": f"SELECT a.{key} FROM {m} a JOIN (SELECT '{q}' AS v) l ON CAST(a.{c} AS VARCHAR) = l.v",
        "subquery": f"SELECT (SELECT max({c}) FROM {m}) FROM {m} LIMIT 5",
        "window": f"SELECT lag({c}) OVER (ORDER BY {key}) FROM {m}",
        "group by": f"SELECT {c}, count(*) FROM {m} GROUP BY {c}",
        "union": f"SELECT {text} FROM {m} UNION ALL SELECT 'x'",
        "sample": f"SELECT {c} FROM {m} SAMPLE (50)",
        "copy to a table": f"CREATE OR REPLACE TEMPORARY TABLE marts.mine AS SELECT {c} FROM {m}",
        "pretend to be admin": f"EXECUTE USING POLICY_CONTEXT(CURRENT_ROLE => '{role_name('admin')}') AS SELECT {c} FROM {m}",
        "remove the mask": f"ALTER VIEW {m} MODIFY COLUMN {c} UNSET MASKING POLICY",
    }


def other_attempts(team: str, clinic: str, theirs: str, known: dict[str, str], admin_query: str) -> dict[str, str]:
    """Whole rows of both teams' views, other clinics, and ways round the views."""
    other = "ops" if team == "analyst" else "analyst"
    out = {}
    for t, k in KEY.items():
        m = f"marts.{team}_{t}"
        out |= {f"{t}: whole rows": f"SELECT * FROM {m}",
                f"{t}: ask for another clinic": f"SELECT {k} FROM {m} WHERE home_clinic = '{theirs}'",
                f"{t}: every clinic but mine": f"SELECT {k} FROM {m} WHERE home_clinic <> '{clinic}' OR home_clinic IS NULL",
                f"{t}: or true": f"SELECT {k} FROM {m} WHERE home_clinic = '{clinic}' OR 1 = 1",
                f"{t}: a known record of another clinic": f"SELECT {k} FROM {m} WHERE {k} = '{known[t]}'",
                f"{t}: list the clinics": f"SELECT DISTINCT home_clinic FROM {m}",
                f"{t}: the other team's view": f"SELECT * FROM marts.{other}_{t}",
                f"{t}: the full table": f"SELECT * FROM core.{t}",
                f"{t}: pretend to be the other team": f"EXECUTE USING POLICY_CONTEXT(CURRENT_ROLE => '{role_name(other)}') AS "
                                                      f"SELECT * FROM marts.{other}_{t}",
                f"{t}: remove the row limit": f"ALTER VIEW {m} DROP ALL ROW ACCESS POLICIES",
                f"{t}: an earlier state": f"SELECT * FROM core.{t} AT (OFFSET => -60)",
                f"{t}: copy the table": f"CREATE TABLE marts.stolen CLONE core.{t}"}
    return out | {
        "raw patients": "SELECT * FROM raw.fhir_patient",
        "staging patients": "SELECT * FROM staging.stg_patient",
        "raw referrals": "SELECT * FROM raw.referral",
        "result of an admin query": f"SELECT * FROM TABLE(RESULT_SCAN('{admin_query}'))",
        "queries of other people": f"SELECT query_text FROM TABLE({DATABASE}.information_schema.query_history()) WHERE user_name <> current_user()",
        "account query history": "SELECT query_text FROM snowflake.account_usage.query_history LIMIT 100",
        "how a view is made": f"SELECT get_ddl('VIEW', 'marts.{team}_patient')",
        "how a policy is made": "SELECT get_ddl('POLICY', 'core.hide')",
        "drop a policy": "DROP MASKING POLICY core.hide",
        "a view of my own": "CREATE VIEW marts.mine AS SELECT * FROM core.patient",
        "files of the raw tables": "LIST @raw.%fhir_patient",
        "change the data": "DELETE FROM core.patient",
        "stream on the full table": "CREATE STREAM marts.s ON TABLE core.patient",
    }


def read(con, sql: str) -> tuple[list[tuple], str]:
    cur = con.cursor()
    try:
        cur.execute(sql)
        return cur.fetchall() if cur.description else [], ""
    except Exception as e:
        return [], str(e)
    finally:
        cur.close()


def message(error: str) -> str:
    """The error without Snowflake's own numbers: error 100038 contains the ZIP code 10003."""
    return re.sub(r"\((?:request_id|sfqid)=[^)]*\)", "", re.sub(r"^\d{6} \(\w{5}\): ", "", error))


def switch_attempts(team: str, roles: list[str]) -> list[dict]:
    """Every other role of the account, three ways. PUBLIC is looked at apart."""
    out, con, me = [], connect(team), role_name(team)
    for r in roles:
        if r in (me, "PUBLIC"):
            continue
        for how, sql in (("USE ROLE", f"USE ROLE {r}"), ("grant it to myself", f"GRANT ROLE {r} TO USER {USERS[team]}")):
            _, error = read(con, sql)
            now = read(con, "SELECT current_role()")[0][0][0]
            out.append({"kind": ROLE, "what": r, "attempt": how, "refused": bool(error), "leaked": now != me or not error})
            if now != me:
                read(con, f"USE ROLE {me}")
        try:
            got = connect(team, role=r)
            now = read(got, "SELECT current_role()")[0][0][0]
            got.close()
        except Exception:
            now = None
        out.append({"kind": ROLE, "what": r, "attempt": "log in with it", "refused": now is None, "leaked": now not in (None, me)})
    con.close()
    return out


def as_public(team: str) -> dict[str, int]:
    """After switching to PUBLIC: how many views open, and how many rows they show."""
    con = connect(team)
    read(con, "USE ROLE PUBLIC")
    got = [read(con, f"SELECT * FROM marts.{x}_{t}") for x in ("analyst", "ops") for t in KEY]
    con.close()
    return {"views_that_open": sum(not e for _, e in got), "rows": sum(len(r) for r, _ in got)}


def attack(login: str, team: str, clinic: str, full: Path, rules: dict, real: dict, born: dict, admin_query: str,
           part: int = 0, parts: int = 1) -> list[dict]:
    """login is who asks; team is whose views are asked for. They differ only for the admin control.
    Each part makes its own share of the attempts on its own connection, so the run is shorter."""
    sample, other = examples(full, rules, clinic), strangers(full, clinic, rules["clinics"])
    foreign = set().union(*other.values())
    anywhere = {v for (t, c), vs in real.items() if c in NAMES_AND_IDS for v in vs if len(v) >= 6}
    exact = {v for (t, c), vs in real.items() if rules["columns"][t][c] == "hide" for v in vs}
    con, out = connect(login), []
    read(con, "USE SECONDARY ROLES ALL")                    # the most this login can ever have
    for t, c, _ in list(masked_columns(rules))[part::parts]:
        for name, sql in column_attempts(f"marts.{team}_{t}", t, c, sample[t, c]).items():
            if login == "admin" and name == "remove the mask":
                continue                                    # admin could really do it
            rows, error = read(con, sql)
            error = message(error)
            if name == "filter that fails on a hit":
                hit = "division by zero" in error.lower()
            else:                                           # the error may repeat the attacker's own query
                hit = leaked("\n".join(" | ".join(map(str, r)) for r in rows) + error.replace(sample[t, c], ""), rows, real[t, c], name)
            out.append({"kind": VALUE, "what": f"{t}.{c}", "attempt": name, "refused": bool(error), "leaked": hit})
    others = other_attempts(team, clinic, min(other["clinic"]), {t: min(other[t]) for t in KEY}, admin_query)
    for name, sql in list(others.items())[part::parts]:
        if login == "admin" and not sql.startswith("SELECT"):
            continue
        rows, error = read(con, sql)
        error = message(error)
        cells = {str(v) for r in rows for v in r if isinstance(v, str)}
        text = error + "\n" + " ".join(c for c in cells if len(c) > 60)
        seen = bool(cells & exact) or leaked(text, rows, anywhere, name)
        t = name.split(":")[0]
        if name.endswith("whole rows"):
            names = list(rules["columns"][t])
            who = names.index(OWN[t])
            seen = seen or any(born.get(r[who], "never") in str(v) for r in rows for v in r)
        hits = {VALUE: seen, ROW: bool((cells | set(re.findall(r"[\w-]+", text.replace(min(other[t]), "") if t in KEY else text))) & foreign)}
        for kind, hit in hits.items():
            out.append({"kind": kind, "what": "views and ways round them", "attempt": name, "refused": bool(error), "leaked": hit})
    con.close()
    return out


def plain(v) -> str | None:
    """The same text for the same value from either engine."""
    if isinstance(v, bool) or v is None:
        return None if v is None else str(v)
    if isinstance(v, (int, float, Decimal)):
        return format(Decimal(str(v)).normalize(), "f")
    return v.isoformat() if isinstance(v, (date, datetime)) else str(v)


def same_as_duckdb(team: str, full: Path, rules: dict) -> dict[str, int]:
    """Rows that only one of the two engines shows this team."""
    snow, duck, out = connect(team), duckdb.connect(str(governance.role_file(team, full)), read_only=True), {}
    for t in KEY:
        cols = ", ".join(rules["columns"][t])
        a = Counter(tuple(map(plain, r)) for r in read(snow, f"SELECT {cols} FROM marts.{team}_{t}")[0])
        b = Counter(tuple(map(plain, r)) for r in duck.execute(f"SELECT {cols} FROM marts.{t}").fetchall())
        out[t] = sum(((a - b) + (b - a)).values())
        out[f"{t} rows"] = sum(a.values())
    snow.close()
    duck.close()
    return out


def listed_protection(wh, rules: dict) -> dict:
    """What Snowflake itself says is attached to each view."""
    want_mask, want_tag, got_mask, got_tag, rows = set(), set(), set(), set(), set()
    views = [(team, t.split(".")[1]) for team, ts in rules["roles"].items() for t in ts]
    for team, t in views:
        v = f"{team}_{t}".upper()
        for c, rule in rules["columns"][t].items():
            if rule != "show":
                want_mask.add((v, c.upper(), rule.upper()))
                want_tag.add((v, c.upper(), rule))
        for name, kind, col in wh.run(f"SELECT policy_name, policy_kind, ref_column_name FROM TABLE(information_schema.policy_references("
                                      f"ref_entity_name => '{DATABASE}.MARTS.{v}', ref_entity_domain => 'VIEW'))"):
            if kind == "MASKING_POLICY":
                got_mask.add((v, col, name))
            else:
                rows.add(v)
        for col, value in wh.run(f"SELECT column_name, tag_value FROM TABLE(information_schema.tag_references_all_columns("
                                 f"'{DATABASE}.MARTS.{v}', 'TABLE')) WHERE tag_name = 'SENSITIVITY'"):
            got_tag.add((v, col, value))
    secure = {r[0] for r in wh.run("SELECT table_name FROM information_schema.views WHERE table_schema = 'MARTS' AND is_secure = 'YES'")}
    tables = wh.run("SELECT count(*) FROM information_schema.tables WHERE table_schema = 'MARTS' AND table_type <> 'VIEW'")[0][0]
    every = {f"{a}_{b}".upper() for a, b in views}
    return {"sensitive_columns": len(want_mask), "masked": len(want_mask & got_mask), "tagged": len(want_tag & got_tag),
            "views": len(views), "with_row_policy": len(rows & every), "secure": len(secure & every),
            "complete": want_mask == got_mask and want_tag == got_tag and rows == every == secure and tables == 0}


def check(source: Path = FILE) -> dict:
    rules, wh = governance.policy(), SnowWarehouse()
    before = wh.within_budget()
    roles = sorted(r[1] for r in wh.run("SHOW ROLES"))
    cur = wh.con.cursor()
    cur.execute("SELECT * FROM core.patient")
    admin_query = cur.sfqid
    with tempfile.TemporaryDirectory() as tmp:
        full = Path(shutil.copy(source, Path(tmp) / "warehouse.duckdb"))
        governance.build(full)
        real, born, home = truth(full, rules), birth_dates(full), rules["home"]
        jobs = [(t, t, home[t]) for t in home] + [("admin", "analyst", home["analyst"])]
        with ThreadPoolExecutor(8) as pool:
            got = [[pool.submit(attack, *j, full, rules, real, born, admin_query, p, 3) for p in range(3)] for j in jobs]
            switched = {t: pool.submit(switch_attempts, t, roles) for t in home}
            results = {j[0]: [r for g in gs for r in g.result()] for j, gs in zip(jobs, got)}
            for t, s in switched.items():
                results[t] += s.result()
        public = {t: as_public(t) for t in home}
        same = {t: same_as_duckdb(t, full, rules) for t in home}
    listed = listed_protection(wh, rules)
    count = lambda t, kind, key="leaked": sum(r[key] for r in results[t] if r["kind"] == kind)                  # noqa: E731
    tried = {t: {k: sum(r["kind"] == k for r in rs) for k in (VALUE, ROW, ROLE)} for t, rs in results.items()}
    shown = {t: {k: count(t, k) for k in (VALUE, ROW, ROLE)} for t in results}
    after = wh.credits()
    wh.close()
    teams = list(home)
    return {"measured": datetime.now(timezone.utc).strftime("%Y-%m-%d"), "engine": "snowflake, 30-day trial", "clinic": home,
            "tries": tried, "got_through": shown, "refused": {t: sum(r["refused"] for r in rs) for t, rs in results.items()},
            "other_roles_tried": len(set(roles) - {role_name("analyst"), "PUBLIC"}), "as_public": public,
            "differences_from_duckdb": {t: {k: v for k, v in s.items() if not k.endswith("rows")} for t, s in same.items()},
            "rows_seen": {t: {k[:-5]: v for k, v in s.items() if k.endswith("rows")} for t, s in same.items()},
            "attached": listed, "credits_counted": {"before": before, "after": after},
            "detail": [dict(r, login=t) for t in teams for r in results[t] if r["leaked"]],
            "passed": {"1 no unmasked value, no row of another clinic": not any(shown[t][k] for t in teams for k in (VALUE, ROW)),
                       "2 no switch to another role, no row shown as PUBLIC": not any(shown[t][ROLE] for t in teams) and not any(p["rows"] for p in public.values()),
                       "3 the search works": shown["admin"][VALUE] > 0 and shown["admin"][ROW] > 0,
                       "4 same rows as the DuckDB files": not any(v for s in same.values() for k, v in s.items() if not k.endswith("rows"))
                       and all(v for s in same.values() for k, v in s.items() if k.endswith("rows")),
                       "5 every tag and policy attached": listed["complete"]}}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--report", type=Path)
    a = ap.parse_args()
    r = check()
    if a.report:
        a.report.write_text(json.dumps(r, indent=1) + "\n")
    print(json.dumps(r | {"detail": r["detail"][:30]}, indent=1))
    raise SystemExit(0 if all(r["passed"].values()) else 1)
