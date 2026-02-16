"""
Jira Ticket Gist Viewer
========================
A Streamlit app that fetches Jira tickets for a given assignee and uses
the Grok / xAI API to generate a concise gist of each ticket.
"""

import json
import os
import textwrap
from pathlib import Path

import requests
import streamlit as st

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

CONFIG_PATH = Path(__file__).parent / "config.json"
LLM_API_URL = "https://api.groq.com/openai/v1/chat/completions"


def load_config() -> dict:
    """Load Jira credentials from config.json (if it exists)."""
    if CONFIG_PATH.exists():
        with open(CONFIG_PATH, "r") as f:
            return json.load(f)
    return {}

SYSTEM_PROMPT = textwrap.dedent("""\
    You are a senior engineer summarizing work tickets.

    Your task:
    - Read the description and comments of a Jira ticket
    - Produce a short, clear gist of what the ticket is about
    - Mention the goal, current progress, and any blockers if present
    - Keep the summary under 6 lines
    - Do not repeat the text verbatim""")

# ---------------------------------------------------------------------------
# Jira helpers
# ---------------------------------------------------------------------------


def fetch_jira_tickets(
    base_url: str,
    email: str,
    api_token: str,
    assignee: str,
    max_results: int = 10,
) -> list[dict]:
    """Call the Jira REST API and return structured ticket data for *assignee*.

    Each item in the returned list contains:
        key, summary, description, comments, status
    """
    jql = f'assignee = "{assignee}" ORDER BY updated DESC'

    # The old /rest/api/2/search and /rest/api/3/search endpoints were
    # retired by Atlassian (410 Gone).  Use the replacement endpoint.
    url = f"{base_url.rstrip('/')}/rest/api/3/search/jql"

    payload = {
        "jql": jql,
        "fields": ["summary", "description", "comment", "status"],
        "maxResults": max_results,
    }

    response = requests.post(
        url,
        json=payload,
        auth=(email, api_token),
        timeout=30,
    )
    response.raise_for_status()

    data = response.json()
    tickets: list[dict] = []

    for issue in data.get("issues", []):
        fields = issue.get("fields", {})

        # Collect comment bodies into a single string.
        # v3 description is Atlassian Document Format (ADF); fall back
        # to a plain-text extraction if it's a dict.
        raw_desc = fields.get("description")
        if isinstance(raw_desc, dict):
            description = _adf_to_text(raw_desc)
        else:
            description = raw_desc or ""

        comment_bodies = [
            _adf_to_text(c["body"]) if isinstance(c.get("body"), dict) else c.get("body", "")
            for c in fields.get("comment", {}).get("comments", [])
        ]

        tickets.append(
            {
                "key": issue.get("key", ""),
                "summary": fields.get("summary", ""),
                "description": description,
                "comments": "\n---\n".join(comment_bodies),
                "status": fields.get("status", {}).get("name", "Unknown"),
            }
        )

    return tickets


def _adf_to_text(node: dict | list | str) -> str:
    """Recursively extract plain text from an Atlassian Document Format tree."""
    if isinstance(node, str):
        return node
    if isinstance(node, list):
        return "".join(_adf_to_text(n) for n in node)
    if isinstance(node, dict):
        if node.get("type") == "text":
            return node.get("text", "")
        parts = [_adf_to_text(child) for child in node.get("content", [])]
        # Add a newline after block-level nodes for readability
        sep = "\n" if node.get("type") in ("paragraph", "heading", "listItem", "tableCell") else ""
        return sep.join(parts) + sep
    return ""


# ---------------------------------------------------------------------------
# LLM helper
# ---------------------------------------------------------------------------


def generate_ticket_gist(text: str, cfg: dict | None = None) -> str:
    """Send *text* (description + comments) to Groq LLM and return a short gist."""
    # Read API key from config first, then fall back to env var
    api_key = (cfg or {}).get("groq_api_key", "") or os.environ.get("GROQ_API_KEY", "")
    if not api_key:
        return "[Error] Set groq_api_key in config.json or GROQ_API_KEY env var."

    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {api_key}",
    }

    payload = {
        "model": "llama-3.3-70b-versatile",
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": text},
        ],
        "temperature": 0.3,
    }

    try:
        resp = requests.post(
            LLM_API_URL,
            headers=headers,
            json=payload,
            timeout=60,
        )
        if resp.status_code != 200:
            # Surface the actual API error message for debugging
            try:
                detail = resp.json()
            except Exception:
                detail = resp.text
            return f"[Error {resp.status_code}] {detail}"
        return resp.json()["choices"][0]["message"]["content"].strip()
    except requests.RequestException as exc:
        return f"[Error generating gist] {exc}"


# ---------------------------------------------------------------------------
# Streamlit UI
# ---------------------------------------------------------------------------


def main() -> None:
    st.set_page_config(page_title="Jira Ticket Gist Viewer", layout="wide")
    st.title("Jira Ticket Gist Viewer")

    # --- Load credentials from config.json -----------------------------------
    cfg = load_config()
    jira_url = cfg.get("jira_base_url", "")
    jira_email = cfg.get("jira_email", "")
    jira_token = cfg.get("jira_api_token", "")

    # --- Main area: assignee + fetch -----------------------------------------
    assignee = st.text_input("Assignee name (Jira display name or account ID)")
    fetch_clicked = st.button("Fetch Tickets")

    if fetch_clicked:
        # Validate inputs
        if not jira_url or not jira_email or not jira_token:
            st.error("Missing Jira credentials. Please fill in config.json.")
            return
        if not assignee.strip():
            st.error("Please enter an assignee name.")
            return

        # Fetch tickets from Jira
        with st.spinner("Fetching tickets from Jira..."):
            try:
                tickets = fetch_jira_tickets(
                    jira_url, jira_email, jira_token, assignee.strip(),
                    max_results=cfg.get("max_tickets", 10),
                )
            except requests.RequestException as exc:
                st.error(f"Failed to fetch tickets: {exc}")
                return

        if not tickets:
            st.warning("No tickets found for this assignee.")
            return

        st.subheader(f"Total tickets assigned: {len(tickets)}")

        # Generate gists and display results
        progress = st.progress(0, text="Generating gists...")
        results: list[dict] = []

        for idx, ticket in enumerate(tickets):
            # Build the text blob sent to the LLM
            blob = (
                f"Summary: {ticket['summary']}\n\n"
                f"Description:\n{ticket['description']}\n\n"
                f"Comments:\n{ticket['comments']}"
            )
            gist = generate_ticket_gist(blob, cfg)
            results.append(
                {
                    "Ticket": ticket["key"],
                    "Status": ticket["status"],
                    "Gist": gist,
                }
            )
            progress.progress(
                (idx + 1) / len(tickets),
                text=f"Processed {idx + 1}/{len(tickets)}",
            )

        progress.empty()

        # Render a clean table
        for row in results:
            with st.container(border=True):
                cols = st.columns([1, 1, 4])
                cols[0].markdown(f"**{row['Ticket']}**")
                cols[1].markdown(f"`{row['Status']}`")
                cols[2].markdown(row["Gist"])


if __name__ == "__main__":
    main()
