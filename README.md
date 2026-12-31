# SEO PDF Chatbot (no LLM)

Upload PDFs and ask questions. It replies with the most relevant sentences from your PDFs, with page numbers. No API key, no model, no cost per question.

## Deploy on Render
1. Put these files in a private GitHub repo, with `render.yaml` at the top level (keep the `docs/` folder).
2. In Render: **New > Blueprint**, then select the repo.
3. Enter `APP_PASSWORD` (letters and numbers) when asked.
4. Open the `.onrender.com` address, enter the password, upload a PDF and ask.

Already deployed the old version? Push these files to the same repo and redeploy. You can delete `LLM_*`, `CHAT_MODEL` and `EMBED_MODEL` in the dashboard.

## Run locally
    pip install -r requirements.txt
    python main.py      # http://localhost:8000

## Limits
- It quotes your PDF; it does not rewrite, reason or translate. Use words that appear in the document.
- On Render's free plan, uploads are lost on sleep, restart or redeploy. Put permanent PDFs in `docs/`.
- Scanned PDFs need OCR first. Images and charts are not read.
- Add your own synonyms in `SYNONYMS` in `rag.py`.
