"""Tests for the embeddings module."""

import json
import sqlite3
from pathlib import Path
from unittest import mock

import httpx
import pytest

from src.db_schema import create_schema
from src.embeddings import (
    _get_api_key,
    _encode_text_for_document,
    compute_embedding,
    store_embedding,
    get_embedding_from_db,
    get_or_compute_embedding,
    get_or_compute_topic_embedding,
    DEFAULT_MODEL,
    TOPIC_ID,
    TOPIC_SENTENCE,
    API_ENDPOINT,
)
from src import baselines


def _make_db_with_papers(papers: list[dict]) -> sqlite3.Connection:
    """Create an in-memory SQLite DB with papers table populated."""
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    create_schema(conn)
    for p in papers:
        conn.execute(
            """
            INSERT INTO papers (title, authors, year, abstract, publication_title, doi, keywords)
            VALUES (:title, :authors, :year, :abstract, :publication_title, :doi, :keywords)
            """,
            p,
        )
    conn.commit()
    return conn


SAMPLE_PAPERS = [
    {
        "title": "Power Analysis of SRAM PUFs",
        "authors": "Smith, John",
        "year": 2023,
        "abstract": (
            "This paper presents a comprehensive power analysis attack on SRAM-based "
            "physical unclonable functions. We demonstrate that side-channel leakage "
            "can be exploited to clone PUF responses."
        ),
        "publication_title": "IEEE TIFS",
        "doi": "10.1/p1",
        "keywords": "PUF, power analysis",
    },
]


# ---------------------------------------------------------------------------
# API key functions
# ---------------------------------------------------------------------------

def test_get_api_key_with_parameter():
    """Test getting API key from parameter."""
    key = _get_api_key("test_api_key")
    assert key == "test_api_key"


def test_get_api_key_with_environment_variable(monkeypatch):
    """Test getting API key from environment variable."""
    monkeypatch.setenv("UNIPASSAU_EMBEDDING_API_KEY", "env_api_key")
    key = _get_api_key(None)
    assert key == "env_api_key"


def test_get_api_key_raises_without_key():
    """Test that _get_api_key raises when no key is provided."""
    with pytest.raises(ValueError, match="Uni Passau embedding API key is required"):
        _get_api_key(None)


# ---------------------------------------------------------------------------
# Text encoding functions
# ---------------------------------------------------------------------------

def test_encode_text_for_document():
    """Test that text is encoded with '- ' prefix for document encoding."""
    text = "This is a test abstract."
    encoded = _encode_text_for_document(text)
    assert encoded == "- This is a test abstract."


# ---------------------------------------------------------------------------
# Embedding storage functions
# ---------------------------------------------------------------------------

def test_store_embedding_and_retrieve():
    """Test storing and retrieving an embedding from the database."""
    conn = _make_db_with_papers(SAMPLE_PAPERS)
    paper_id = conn.execute("SELECT id FROM papers WHERE doi = ?", ("10.1/p1",)).fetchone()["id"]
    
    embedding = [0.1, 0.2, 0.3, 0.4, 0.5]
    
    # Store embedding
    store_embedding(conn, paper_id, DEFAULT_MODEL, embedding)
    
    # Retrieve embedding
    retrieved = get_embedding_from_db(conn, paper_id, DEFAULT_MODEL)
    assert retrieved == embedding
    
    # Test retrieval with different model returns None
    retrieved_other = get_embedding_from_db(conn, paper_id, "other-model")
    assert retrieved_other is None


def test_paper_embeddings_table_schema():
    """Test that the paper_embeddings table has the correct schema."""
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    create_schema(conn)
    
    # Check table exists
    tables = conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    table_names = [t["name"] for t in tables]
    assert "paper_embeddings" in table_names
    
    # Check columns
    columns = {row[1] for row in conn.execute("PRAGMA table_info(paper_embeddings)").fetchall()}
    assert "paper_id" in columns
    assert "model_name" in columns
    assert "embedding_vector" in columns
    assert "computed_at" in columns


# ---------------------------------------------------------------------------
# API client functions (mocked)
# ---------------------------------------------------------------------------

def test_compute_embedding_success(monkeypatch):
    """Test successful embedding computation via the API."""
    # Mock the httpx response
    mock_response = mock.Mock()
    mock_response.json.return_value = {
        "data": [
            {"embedding": [0.1, 0.2, 0.3, 0.4, 0.5]}
        ]
    }
    mock_response.raise_for_status = mock.Mock()
    
    # Create a proper context manager mock for httpx.Client
    mock_client = mock.MagicMock()
    mock_client.__enter__.return_value = mock_client
    mock_client.__exit__.return_value = False
    mock_client.post.return_value = mock_response
    
    # Patch httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda **kwargs: mock_client)
    
    embedding = compute_embedding("test text", model=DEFAULT_MODEL, api_key="test_key")
    assert embedding == [0.1, 0.2, 0.3, 0.4, 0.5]
    
    # Verify the request was made correctly
    mock_client.post.assert_called_once()
    call_args = mock_client.post.call_args
    assert call_args[0][0] == API_ENDPOINT
    payload = call_args[1]["json"]
    assert payload["model"] == DEFAULT_MODEL
    assert payload["input"] == ["- test text"]
    headers = call_args[1]["headers"]
    assert headers["Authorization"] == "Bearer test_key"


def test_compute_embedding_raises_on_error(monkeypatch):
    """Test that compute_embedding raises on API error."""
    mock_response = mock.Mock()
    mock_response.raise_for_status.side_effect = httpx.HTTPStatusError(
        "401 Unauthorized", request=mock.Mock(), response=mock.Mock()
    )
    
    # Create a proper context manager mock for httpx.Client
    mock_client = mock.MagicMock()
    mock_client.__enter__.return_value = mock_client
    mock_client.__exit__.return_value = False
    mock_client.post.return_value = mock_response
    
    monkeypatch.setattr(httpx, "Client", lambda **kwargs: mock_client)
    
    with pytest.raises(httpx.HTTPStatusError):
        compute_embedding("test text", model=DEFAULT_MODEL, api_key="test_key")


# ---------------------------------------------------------------------------
# get_or_compute_embedding function
# ---------------------------------------------------------------------------

def test_get_or_compute_embedding_from_db():
    """Test that get_or_compute_embedding retrieves from the database when available."""
    conn = _make_db_with_papers(SAMPLE_PAPERS)
    paper_id = conn.execute("SELECT id FROM papers WHERE doi = ?", ("10.1/p1",)).fetchone()["id"]
    
    embedding = [0.1, 0.2, 0.3, 0.4, 0.5]
    store_embedding(conn, paper_id, DEFAULT_MODEL, embedding)
    
    # Should retrieve from DB, not compute
    retrieved = get_or_compute_embedding(conn, paper_id, model_name=DEFAULT_MODEL, api_key="test_key")
    assert retrieved == embedding


def test_get_or_compute_embedding_computes_and_stores(monkeypatch):
    """Test that get_or_compute_embedding computes and stores when not in DB."""
    conn = _make_db_with_papers(SAMPLE_PAPERS)
    paper_id = conn.execute("SELECT id FROM papers WHERE doi = ?", ("10.1/p1",)).fetchone()["id"]
    
    # Mock the httpx response for compute_embedding
    mock_response = mock.Mock()
    mock_response.json.return_value = {
        "data": [
            {"embedding": [0.6, 0.7, 0.8, 0.9, 1.0]}
        ]
    }
    mock_response.raise_for_status = mock.Mock()
    
    # Create a proper context manager mock for httpx.Client
    mock_client = mock.MagicMock()
    mock_client.__enter__.return_value = mock_client
    mock_client.__exit__.return_value = False
    mock_client.post.return_value = mock_response
    
    monkeypatch.setattr(httpx, "Client", lambda **kwargs: mock_client)
    
    # Should compute and store
    embedding = get_or_compute_embedding(conn, paper_id, model_name=DEFAULT_MODEL, api_key="test_key")
    assert embedding == [0.6, 0.7, 0.8, 0.9, 1.0]
    
    # Verify it was stored in the database
    retrieved = get_embedding_from_db(conn, paper_id, DEFAULT_MODEL)
    assert retrieved == [0.6, 0.7, 0.8, 0.9, 1.0]


def test_get_or_compute_embedding_paper_not_found():
    """Test that get_or_compute_embedding raises when paper is not found."""
    conn = _make_db_with_papers(SAMPLE_PAPERS)
    
    with pytest.raises(ValueError, match="Paper 999 not found"):
        get_or_compute_embedding(conn, paper_id=999, model_name=DEFAULT_MODEL, api_key="test_key")


# ---------------------------------------------------------------------------
# Embedding baseline exporter tests
# ---------------------------------------------------------------------------

def test_export_embedding_jsonl_three_class(tmp_path):
    """Test that export_embedding_jsonl produces correct 3-class decisions."""
    conn = _make_db_with_papers(SAMPLE_PAPERS)
    out = tmp_path / "embedding.jsonl"
    
    # Paper vectors are mocked; the topic vector is pre-seeded in the
    # topic_embeddings cache so no API call is made.
    mock_paper_emb = [0.6, 0.6, 0.6, 0.6, 0.6]
    _seed_topic_row(conn, TOPIC_ID, [0.5, 0.5, 0.5, 0.5, 0.5])

    with mock.patch.object(baselines, '_compute_paper_embeddings_batched', return_value={1: mock_paper_emb}):
        n = baselines.export_embedding_jsonl(
            conn, out, model_name="octen-embedding-8b", threshold=0.3, run=1, api_key="test_key"
        )
    
    assert n == 1
    lines = [json.loads(l) for l in out.read_text().splitlines() if l.strip()]
    assert len(lines) == 1
    rec = lines[0]
    assert rec["method"] == "embedding"
    assert rec["model"] == "octen-embedding-8b"
    assert rec["decision"] in ("in-scope", "out-of-scope", "hybrid")
    assert rec["temperature"] == 0.0
    assert "octen-embedding-8b cosine similarity" in rec["rationale"]


# ---------------------------------------------------------------------------
# Topic embedding cache (get_or_compute_topic_embedding)
# ---------------------------------------------------------------------------

def _make_topic_db() -> sqlite3.Connection:
    """In-memory DB with the full schema (incl. topic_embeddings) applied."""
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    from src.db_schema import ensure_schema
    ensure_schema(conn)
    return conn


def _seed_topic_row(conn, topic_id, vector, topic_text=TOPIC_SENTENCE, model_name=DEFAULT_MODEL):
    conn.execute(
        "INSERT INTO topic_embeddings (topic_id, topic_text, model_name, embedding_vector, computed_at) "
        "VALUES (?, ?, ?, ?, current_timestamp)",
        (topic_id, topic_text, model_name, json.dumps(vector)),
    )
    conn.commit()


def test_get_or_compute_topic_embedding_cache_hit_no_api_call(monkeypatch):
    """A cached row with matching text is returned without any API call."""
    conn = _make_topic_db()
    stored = [0.1, 0.2, 0.3]
    _seed_topic_row(conn, TOPIC_ID, stored)

    mock_compute = mock.Mock(side_effect=AssertionError("API must not be called on a cache hit"))
    monkeypatch.setattr("src.embeddings.compute_embedding", mock_compute)

    result = get_or_compute_topic_embedding(conn, TOPIC_ID, TOPIC_SENTENCE, api_key="test_key")
    assert result == stored
    assert mock_compute.call_count == 0
    conn.close()


def test_get_or_compute_topic_embedding_cache_miss_inserts_and_second_call_hits(monkeypatch):
    """On a miss the API is called once and the row inserted; a second call
    hits the cache (total API calls still 1)."""
    conn = _make_topic_db()
    mock_compute = mock.Mock(return_value=[0.9, 0.8, 0.7])
    monkeypatch.setattr("src.embeddings.compute_embedding", mock_compute)

    first = get_or_compute_topic_embedding(conn, TOPIC_ID, TOPIC_SENTENCE, api_key="test_key")
    assert first == [0.9, 0.8, 0.7]
    assert mock_compute.call_count == 1
    # compute_embedding applies the document-encoding prefix itself.
    assert mock_compute.call_args[0][0] == TOPIC_SENTENCE

    row = conn.execute(
        "SELECT topic_text, embedding_vector FROM topic_embeddings "
        "WHERE topic_id = ? AND model_name = ?",
        (TOPIC_ID, DEFAULT_MODEL),
    ).fetchone()
    assert row is not None
    assert row["topic_text"] == TOPIC_SENTENCE
    assert json.loads(row["embedding_vector"]) == [0.9, 0.8, 0.7]

    second = get_or_compute_topic_embedding(conn, TOPIC_ID, TOPIC_SENTENCE, api_key="test_key")
    assert second == [0.9, 0.8, 0.7]
    assert mock_compute.call_count == 1
    conn.close()


def test_get_or_compute_topic_embedding_text_mismatch_updates_in_place(monkeypatch):
    """A stored row with different topic_text is recomputed and the row is
    updated in place (same id) with the refreshed text."""
    conn = _make_topic_db()
    old_text = "stale topic wording"
    _seed_topic_row(conn, TOPIC_ID, [0.1, 0.2, 0.3], topic_text=old_text)
    old_id = conn.execute("SELECT id FROM topic_embeddings").fetchone()["id"]

    mock_compute = mock.Mock(return_value=[0.4, 0.5, 0.6])
    monkeypatch.setattr("src.embeddings.compute_embedding", mock_compute)

    result = get_or_compute_topic_embedding(conn, TOPIC_ID, TOPIC_SENTENCE, api_key="test_key")
    assert result == [0.4, 0.5, 0.6]
    assert mock_compute.call_count == 1

    rows = conn.execute("SELECT id, topic_text, embedding_vector FROM topic_embeddings").fetchall()
    assert len(rows) == 1  # updated in place, not a second row
    assert rows[0]["id"] == old_id
    assert rows[0]["topic_text"] == TOPIC_SENTENCE
    assert json.loads(rows[0]["embedding_vector"]) == [0.4, 0.5, 0.6]
    conn.close()


def test_embedding_scores_offline_with_cached_topic_and_papers(monkeypatch):
    """Integration: baselines.embedding_scores must run entirely from the
    paper_embeddings + topic_embeddings caches -- the live-compute path is
    gone from the normal path (compute_embedding raises if called)."""
    conn = _make_topic_db()
    conn.execute(
        "INSERT INTO papers (id, title, authors, year, abstract, publication_title, doi) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (1, "Paper", "A", 2020, "abstract", "V", "10.1/x"),
    )
    conn.commit()
    store_embedding(conn, 1, DEFAULT_MODEL, [1.0, 1.0])
    _seed_topic_row(conn, TOPIC_ID, [1.0, 0.0])

    mock_compute = mock.Mock(side_effect=AssertionError("API must not be called when everything is cached"))
    monkeypatch.setattr("src.embeddings.compute_embedding", mock_compute)

    scores = baselines.embedding_scores(conn, model_name=DEFAULT_MODEL, api_key="test_key")
    assert mock_compute.call_count == 0
    assert len(scores) == 1
    assert scores[0][0] == 1
    assert scores[0][1] == pytest.approx(0.5 ** 0.5)
    conn.close()
