# Jira Ticket Gist Viewer

A lightweight Streamlit app that fetches Jira tickets for a given assignee and
generates a concise gist of each ticket using the Grok / xAI API.

## Setup

```bash
cd jira_gist
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
```

Set the Grok API key:

```bash
export OPENAI_API_KEY="your-xai-api-key"
```

## Run

```bash
streamlit run app.py
```

Then open the URL shown in the terminal (usually `http://localhost:8501`).

Fill in your Jira credentials in the sidebar, enter an assignee name, and click
**Fetch Tickets**.
