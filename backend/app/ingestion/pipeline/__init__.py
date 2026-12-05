"""Processing side of ingestion: turn a received document into chunks in the Knowledge Base.

    received ──► extract ──► choose chunker ──► split ──► enrich ──► upload ──► ingest ──► ready
                 extract.py  chunkers/__init__  chunkers/  enrich.py  kb_writer.py         (or failed)

worker.py runs these steps for documents by status. Every step can be re-run safely. See docs/ingestion.md.
"""
