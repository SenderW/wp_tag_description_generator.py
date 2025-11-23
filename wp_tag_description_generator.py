#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
WordPress tag description generator.

Creates descriptions only if the tag description is empty and uses a controlled HTML structure.
The intro starts with one <p>, followed by 3 sections with <h2> and two <p> paragraphs each.
Yoast style fields (focus keyphrase, SEO title <=60 characters, meta description <=150 characters)
are suggested by a chat model. AUTO_MODE allows saving without confirmation.

This script is prepared for public use. All credentials and URLs must be provided by the user,
for example via environment variables.
"""

import os
import re
import json
import time
import html
import base64
import random
import datetime as dt
from typing import Dict, Any, List, Tuple

import requests

# ANSI colors for log output
C_RESET = "\033[0m"
C_INFO = "\033[36m"
C_OK = "\033[32m"
C_WARN = "\033[33m"
C_ERR = "\033[31m"
C_HEADER = "\033[35m"


# =========================
# Configuration
# =========================

# WordPress base URL, user and application password are read from environment variables.
# You can also hard code them here, but that is not recommended for public repositories.
WP_BASE = os.getenv("WP_BASE_URL", "https://example.com").rstrip("/")
WP_USER = os.getenv("WP_APP_USER", "").strip()
WP_APP_PASSWORD = os.getenv("WP_APP_PASSWORD", "").strip()

# Optional: cookie and nonce if you want to use logged in browser context instead of application password.
WP_COOKIE = os.getenv("WP_COOKIE", "").strip()
WP_NONCE = os.getenv("WP_NONCE", "").strip()

# Chat model configuration (for example DeepSeek or an OpenAI compatible API).
LLM_API_KEY = os.getenv("LLM_API_KEY", "").strip()
LLM_ENDPOINT = os.getenv("LLM_ENDPOINT", "https://api.deepseek.com/chat/completions").strip()
LLM_MODEL = os.getenv("LLM_MODEL", "deepseek-chat").strip()
LLM_TIMEOUT = 45

# Script behavior
PER_PAGE = 100
TIMEOUT_S = 30
MAX_PAGES = 1000
RANDOM_DELAY_S = (0.5, 1.5)
VERBOSE = True
AUTO_MODE = False  # a = automatic all tags, m = manual review

SIGNATURE_NAME = "tagcontentcreator"
SIGN_RE = re.compile(r"<!--\s*tagcontentcreator:\s*(\d{4})-(\d{2})-(\d{2})\s*-->\s*$", re.I)

ALLOWED_TAGS = {"h2", "p", "br"}
TAG_RE = re.compile(r"</?([a-zA-Z0-9]+)(\s+[^>]*)?>", re.UNICODE)


# =========================
# HTTP helpers
# =========================

def auth_headers() -> Dict[str, str]:
    """
    Build headers for WordPress REST API requests.
    Uses either cookie plus nonce or basic auth with application password.
    """
    headers = {
        "Accept": "application/json",
        "User-Agent": "tag-description-generator/1.0",
    }
    if WP_COOKIE and WP_NONCE:
        headers["X-WP-Nonce"] = WP_NONCE
        headers["Cookie"] = WP_COOKIE
    else:
        if not (WP_USER and WP_APP_PASSWORD):
            raise RuntimeError(
                "WordPress credentials are missing. "
                "Set WP_APP_USER and WP_APP_PASSWORD or WP_COOKIE and WP_NONCE."
            )
        token = base64.b64encode((WP_USER + ":" + WP_APP_PASSWORD).encode()).decode()
        headers["Authorization"] = "Basic " + token
    return headers


def get_json(url: str, params: Dict[str, Any] = None):
    r = requests.get(url, headers=auth_headers(), params=(params or {}), timeout=TIMEOUT_S)
    if r.status_code >= 400:
        raise RuntimeError("GET " + url + " -> " + str(r.status_code) + ": " + r.text[:300])
    try:
        return r.json(), r
    except Exception:
        raise RuntimeError("GET " + url + " JSON error: " + r.text[:200])


def post_json(url: str, data: Dict[str, Any]):
    r = requests.post(
        url,
        headers={**auth_headers(), "Content-Type": "application/json"},
        data=json.dumps(data),
        timeout=TIMEOUT_S,
    )
    if r.status_code >= 400:
        raise RuntimeError("POST " + url + " -> " + str(r.status_code) + ": " + r.text[:300])
    try:
        return r.json(), r
    except Exception:
        raise RuntimeError("POST " + url + " JSON error: " + r.text[:200])


# =========================
# WordPress REST helpers
# =========================

def check_me() -> None:
    """
    Fetch the current user from WordPress and print the name.
    """
    url = WP_BASE + "/wp-json/wp/v2/users/me"
    data, _ = get_json(url)
    if VERBOSE:
        print(
            C_INFO
            + "Logged in as: "
            + str(data.get("name") or data.get("slug") or "unknown")
            + C_RESET
        )


def list_tags(page: int):
    """
    List tags from WordPress for a given page.
    """
    url = WP_BASE + "/wp-json/wp/v2/tags"
    params = {
        "per_page": PER_PAGE,
        "page": page,
        "orderby": "id",
        "order": "desc",
        "_fields": "id,name,description,slug,count,link,meta",
        "context": "edit",
    }
    try:
        data, _ = get_json(url, params)
        return data if isinstance(data, list) else []
    except RuntimeError as e:
        s = str(e)
        if "rest_forbidden_context" in s or "401" in s:
            # Fallback without _fields if edit context is not allowed.
            data, _ = get_json(url, {k: v for k, v in params.items() if k != "_fields"})
            return data if isinstance(data, list) else []
        raise


def update_tag(tag_id: int, payload: Dict[str, Any]):
    """
    Update a tag via WordPress REST API.
    """
    url = WP_BASE + "/wp-json/wp/v2/tags/" + str(tag_id)
    data, _ = post_json(url, payload)
    return data


# =========================
# HTML sanitizing and structure
# =========================

def sanitize_to_h2_p_only(s: str) -> str:
    """
    Remove all HTML tags except h2, p and br, normalise whitespace.
    """
    s = html.unescape(s or "")
    out = []
    pos = 0
    for m in TAG_RE.finditer(s):
        out.append(re.sub(r"<[^>]+>", "", s[pos:m.start()]))
        tag = m.group(1).lower()
        closing = s[m.start() + 1] == "/"
        if tag in ALLOWED_TAGS:
            out.append(("</" + tag + ">") if closing else ("<" + tag + ">"))
        pos = m.end()
    out.append(s[pos:])
    filtered = "".join(out)
    filtered = re.sub(r"<(?!/?(?:h2|p|br)\b)[^>]*>", "", filtered, flags=re.I)
    filtered = re.sub(r"[ \t]+\n", "\n", filtered)
    filtered = re.sub(r"\n{3,}", "\n\n", filtered).strip()
    return filtered


def build_sections_html(sections):
    """
    Build HTML string from a list of (title, [paragraphs]) tuples.
    """
    parts: List[str] = []
    for title, paras in sections:
        parts.append("<h2>" + html.escape(title) + "</h2>")
        for para in paras:
            parts.append("<p>" + html.escape(para) + "</p>")
    return "\n".join(parts)


def clamp_sections(sections, target: int = 3):
    """
    Ensure that we have exactly target sections and exactly two paragraphs per section.
    """
    sections = sections[:target]
    while len(sections) < target:
        sections.append(("Notes", ["Short note.", "For more information see the website."]))
    fixed: List[Tuple[str, List[str]]] = []
    for title, paras in sections:
        paras = [p for p in paras if p.strip()]
        while len(paras) < 2:
            paras.append("Details will follow.")
        if len(paras) > 2:
            paras = paras[:2]
        fixed.append(((title.strip() or "Notes"), paras))
    return fixed


def enforce_intro_plus_sections(clean_html: str, term: str) -> str:
    """
    Make sure the HTML starts with one <p> as an intro and then exactly
    three <h2> sections with two <p> paragraphs each.
    """
    text = sanitize_to_h2_p_only(clean_html)
    intro_match = re.match(r"(?is)^\s*<p>(.*?)</p>\s*(.*)$", text)
    if intro_match:
        intro = intro_match.group(1).strip()
        rest = intro_match.group(2).strip()
    else:
        intro = 'This overview explains the topic "' + term + '".'
        rest = text
    sections: List[Tuple[str, List[str]]] = []
    pos = 0
    H2_RE = re.compile(r"(?is)<h2>(.*?)</h2>")
    P_RE = re.compile(r"(?is)<p>(.*?)</p>")
    while True:
        h2m = H2_RE.search(rest, pos)
        if not h2m:
            break
        title = html.unescape(h2m.group(1)).strip()
        p1m = P_RE.search(rest, h2m.end())
        if not p1m:
            sections.append((title or "Notes", ["Content will follow.", "Content will follow."]))
            pos = h2m.end()
            continue
        p2m = P_RE.search(rest, p1m.end())
        if not p2m:
            sections.append(
                (
                    title or "Notes",
                    [html.unescape(p1m.group(1)).strip() or "Content will follow.", "Content will follow."],
                )
            )
            pos = p1m.end()
            continue
        p1 = html.unescape(p1m.group(1)).strip()
        p2 = html.unescape(p2m.group(1)).strip()
        sections.append((title or "Notes", [p1 or "Content will follow.", p2 or "Content will follow."]))
        pos = p2m.end()
    sections = clamp_sections(sections, 3)
    body = "<p>" + html.escape(intro) + "</p>\n" + build_sections_html(sections)
    return body


def sign_html(s: str) -> str:
    """
    Append a signature comment with the current date at the end of the HTML.
    """
    sig = "<!-- " + SIGNATURE_NAME + ": " + dt.date.today().isoformat() + " -->"
    if s.endswith(sig):
        return s
    return s.rstrip() + "\n" + sig


# =========================
# Chat model integration
# =========================

def llm_chat(messages, temperature: float = 0.2, max_tokens: int = 1100) -> str:
    """
    Call the configured chat completion API and return the content string.
    The API is expected to be compatible with the OpenAI Chat Completions format.
    """
    if not LLM_API_KEY:
        raise RuntimeError("LLM_API_KEY is not set.")
    headers = {
        "Authorization": "Bearer " + LLM_API_KEY,
        "Content-Type": "application/json",
        "User-Agent": "tag-description-generator/1.0",
    }
    payload = {
        "model": LLM_MODEL,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    r = requests.post(LLM_ENDPOINT, headers=headers, data=json.dumps(payload), timeout=LLM_TIMEOUT)
    if r.status_code >= 400:
        raise RuntimeError("Chat model error " + str(r.status_code) + ": " + r.text[:200])
    data = r.json()
    return data.get("choices", [{}])[0].get("message", {}).get("content", "") or ""


def generate_content(tag_name: str) -> str:
    """
    Use the chat model to generate HTML content for a tag description.
    """
    system = (
        "You write in English. Precise, concise, without filler phrases. "
        "Structure: start with exactly one <p> as an introduction. Then create exactly three sections "
        "with general information about the topic. "
        "Write in clear, easy to read language. "
        "Each section has one <h2> and exactly two <p> paragraphs with about three sentences each. "
        "No other HTML tags. No lists. No links. No images."
    )
    user = (
        "Tag: " + tag_name + "\n"
        "Create HTML following these rules. Only use <p> and <h2>. No attributes. "
        "No text before the introductory <p>. No closing formula."
    )
    raw = llm_chat(
        [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        temperature=0.3,
        max_tokens=1000,
    )
    html_only = sanitize_to_h2_p_only(raw)
    return enforce_intro_plus_sections(html_only, tag_name)


def generate_yoast(tag_name: str):
    """
    Use the chat model to suggest Yoast style SEO fields for a tag.
    """
    system = (
        "Return valid JSON only. English. Fields: focus_keyphrase, title, meta_desc. "
        "title must be <= 60 characters and contain the tag text. "
        "meta_desc must be one full sentence as an SEO meta description."
    )
    user = (
        "Tag: " + tag_name + "\n"
        "Create JSON with fields: focus_keyphrase, title, meta_desc. "
        "No explanations."
    )
    raw = llm_chat(
        [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        temperature=0.2,
        max_tokens=250,
    )
    m = re.search(r"\{.*\}", raw, flags=re.S)
    if not m:
        return {
            "focus_keyphrase": tag_name,
            "title": tag_name + ": overview",
            "meta_desc": "Short overview of " + tag_name + ".",
        }
    try:
        data = json.loads(m.group(0))
        fk = str(data.get("focus_keyphrase") or tag_name).strip()
        title = str(data.get("title") or (tag_name + ": overview")).strip()
        desc = str(data.get("meta_desc") or ("Short overview of " + tag_name + ".")).strip()
        if len(title) > 60:
            title = title[:60].rstrip()
        if len(desc) > 150:
            desc = desc[:150].rstrip()
        if tag_name.lower() not in title.lower():
            base = title
            if len(tag_name) + 2 + len(base) <= 60:
                title = tag_name + ": " + base
            else:
                title = tag_name + ": overview"
        return {"focus_keyphrase": fk, "title": title, "meta_desc": desc}
    except Exception:
        return {
            "focus_keyphrase": tag_name,
            "title": tag_name + ": overview",
            "meta_desc": "Short overview of " + tag_name + ".",
        }


# =========================
# Processing flow
# =========================

def maybe_sleep() -> None:
    """
    Sleep for a random short time to avoid hitting rate limits.
    """
    time.sleep(random.uniform(*RANDOM_DELAY_S))


def process_tag(tag: Dict[str, Any]) -> None:
    """
    Process a single WordPress tag: generate description if empty and optionally Yoast fields.
    """
    tag_id = int(tag["id"])
    slug = (tag.get("slug") or ("tag-" + str(tag_id))).strip("/")
    tag_name = tag.get("name") or slug or ("tag-" + str(tag_id))
    public_url = tag.get("link") or (WP_BASE + "/tag/" + slug + "/")
    old_desc = (tag.get("description") or "").strip()

    print(C_HEADER + "\n========================================" + C_RESET)
    print(C_INFO + "Tag URL: " + public_url + C_RESET)
    print(C_INFO + "Tag name: " + tag_name + C_RESET)

    # Rule: if "tagcontentcreator" is in the description, skip Yoast generation
    skip_yoast = bool(re.search(r"tagcontentcreator", old_desc, re.I))

    if old_desc:
        print(
            C_INFO
            + "Description already exists. No new description will be created."
            + C_RESET
        )
        if skip_yoast:
            print(
                C_WARN
                + "Yoast generation skipped because 'tagcontentcreator' was found in the description."
                + C_RESET
            )
            print(C_WARN + "Yoast save is also skipped." + C_RESET)
            return

        # Yoast only, if not skipped
        yoast = None
        try:
            yoast = generate_yoast(tag_name)
            print(C_INFO + "Yoast suggestion:" + C_RESET)
            print("  Focus keyphrase: " + yoast["focus_keyphrase"])
            print("  SEO title     : " + yoast["title"])
            print("  Meta desc     : " + yoast["meta_desc"])
        except Exception as e:
            print(
                C_WARN
                + "[WARN] Chat model Yoast suggestion failed: "
                + str(e)
                + C_RESET
            )

        if AUTO_MODE:
            if yoast:
                payload = {
                    "meta": {
                        "wpseo_focuskw": yoast["focus_keyphrase"],
                        "wpseo_title": yoast["title"],
                        "wpseo_desc": yoast["meta_desc"],
                    }
                }
                try:
                    updated = update_tag(tag_id, payload)
                    print(
                        C_OK + "Yoast fields saved. Response:" + C_RESET,
                        updated.get("id"),
                        updated.get("link", public_url),
                    )
                except Exception as e:
                    print(
                        C_WARN
                        + "[INFO] Yoast meta via REST may not be allowed: "
                        + str(e)
                        + C_RESET
                    )
            return

        confirm = input("Save Yoast fields? [Y/n]: ").strip().lower()
        if confirm in ("", "j", "ja", "y", "yes"):
            if yoast:
                payload = {
                    "meta": {
                        "wpseo_focuskw": yoast["focus_keyphrase"],
                        "wpseo_title": yoast["title"],
                        "wpseo_desc": yoast["meta_desc"],
                    }
                }
                try:
                    updated = update_tag(tag_id, payload)
                    print(
                        C_OK + "Saved. Response:" + C_RESET,
                        updated.get("id"),
                        updated.get("link", public_url),
                    )
                except Exception as e:
                    print(
                        C_WARN
                        + "[INFO] Yoast meta via REST may not be allowed: "
                        + str(e)
                        + C_RESET
                    )
        return

    # Description missing: create new description
    try:
        raw_html = generate_content(tag_name)
    except Exception as e:
        print(
            C_ERR
            + "[ERR] Chat model content generation failed: "
            + str(e)
            + C_RESET
        )
        return

    final_html = sign_html(raw_html)

    print(C_INFO + "\nPreview of description:" + C_RESET)
    preview = re.sub(r"\s+", " ", final_html).strip()
    print(preview[:800] + ("..." if len(preview) > 800 else ""))

    # Yoast, unless skip_yoast
    yoast = None
    if not skip_yoast:
        try:
            yoast = generate_yoast(tag_name)
            print(C_INFO + "Yoast suggestion:" + C_RESET)
            print("  Focus keyphrase: " + yoast["focus_keyphrase"])
            print("  SEO title     : " + yoast["title"])
            print("  Meta desc     : " + yoast["meta_desc"])
        except Exception as e:
            print(
                C_WARN
                + "[WARN] Chat model Yoast suggestion failed: "
                + str(e)
                + C_RESET
            )
            yoast = None
    else:
        print(
            C_WARN
            + "Yoast generation skipped because 'tagcontentcreator' was found in the description."
            + C_RESET
        )

    if AUTO_MODE:
        if skip_yoast or not yoast:
            payload = {"description": final_html}
        else:
            payload = {
                "description": final_html,
                "meta": {
                    "wpseo_focuskw": yoast["focus_keyphrase"],
                    "wpseo_title": yoast["title"],
                    "wpseo_desc": yoast["meta_desc"],
                },
            }
        try:
            updated = update_tag(tag_id, payload)
            print(
                C_OK + "Saved. Response:" + C_RESET,
                updated.get("id"),
                updated.get("link", public_url),
            )
        except Exception as e:
            print(
                C_WARN
                + "[INFO] Update with Yoast failed: "
                + str(e)
                + C_RESET
            )
            try:
                updated = update_tag(tag_id, {"description": final_html})
                print(
                    C_OK + "Description saved. Response:" + C_RESET,
                    updated.get("id"),
                    updated.get("link", public_url),
                )
            except Exception as ex2:
                print(C_ERR + "[ERR] Update failed: " + str(ex2) + C_RESET)
        return

    label = " + Yoast" if (yoast and not skip_yoast) else ""
    confirm = input("\nSave (description" + label + ")? [Y/n]: ").strip().lower()
    if confirm not in ("", "j", "ja", "y", "yes"):
        print(C_WARN + "Cancelled by user." + C_RESET)
        return

    if skip_yoast or not yoast:
        payload = {"description": final_html}
    else:
        payload = {
            "description": final_html,
            "meta": {
                "wpseo_focuskw": yoast["focus_keyphrase"],
                "wpseo_title": yoast["title"],
                "wpseo_desc": yoast["meta_desc"],
            },
        }
    try:
        updated = update_tag(tag_id, payload)
        print(
            C_OK + "Saved. Response:" + C_RESET,
            updated.get("id"),
            updated.get("link", public_url),
        )
    except Exception as e:
        print(
            C_WARN
            + "[INFO] Update with Yoast failed: "
            + str(e)
            + C_RESET
        )
        try:
            updated = update_tag(tag_id, {"description": final_html})
            print(
                C_OK + "Description saved. Response:" + C_RESET,
                updated.get("id"),
                updated.get("link", public_url),
            )
        except Exception as ex2:
            print(C_ERR + "[ERR] Update failed: " + str(ex2) + C_RESET)


def run() -> None:
    """
    Main entry point. Select mode and iterate over all tags.
    """
    global AUTO_MODE
    try:
        check_me()
    except Exception as e:
        print(C_ERR + "[ERR] Authentication failed: " + str(e) + C_RESET)
        return

    try:
        choice = input(
            "Select mode: a = automatic all tags, m = manual review [m]: "
        ).strip().lower()
    except EOFError:
        choice = "m"
    AUTO_MODE = choice == "a"

    for page in range(1, MAX_PAGES + 1):
        try:
            tags = list_tags(page)
        except RuntimeError as e:
            s = str(e)
            if "rest_post_invalid_page_number" in s or "400" in s:
                print(C_INFO + "No more pages." + C_RESET)
                break
            raise
        if not tags:
            print(C_INFO + "No tags on this page." + C_RESET)
            break
        print(
            C_HEADER
            + "\n-- Page "
            + str(page)
            + " | Tags: "
            + str(len(tags))
            + " --"
            + C_RESET
        )
        for tag in tags:
            try:
                process_tag(tag)
            except KeyboardInterrupt:
                print(C_WARN + "Stopped by user." + C_RESET)
                return
            except Exception as ex:
                print(
                    C_ERR
                    + "[ERR] Tag id="
                    + str(tag.get("id"))
                    + " name="
                    + str(tag.get("name"))
                    + ": "
                    + str(ex)
                    + C_RESET
                )
            maybe_sleep()
        if len(tags) < PER_PAGE:
            break


if __name__ == "__main__":
    try:
        run()
    except KeyboardInterrupt:
        print(C_WARN + "Interrupted by user." + C_RESET)
