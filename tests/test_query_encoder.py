from pathlib import Path

import pytest

from jobsearch.config import settings

pytest.importorskip("onnxruntime")
pytest.importorskip("sentence_transformers")
if not (Path(settings().query_model_dir) / "model.onnx").exists():
    pytest.skip("no query model; run make query-model", allow_module_level=True)

QUERIES = [
    "Etwas mit Computern, aber praktisch und ohne Studium",
    "Menschen helfen",
    "Kochen lernen",
]
PASSAGES = [
    "Ausbildung Fachinformatiker\nDu betreust Netzwerke, Server und Arbeitsplätze.",
    "Ausbildung Pflegefachkraft\nDu lernst, Menschen im Alltag zu pflegen und zu begleiten.",
    "Ausbildung Koch/Köchin\nIn unserer Küche lernst du alles von Grund auf.",
]


def test_int8_queries_rank_torch_passages_like_torch_queries():
    """The API's int8 queries search vectors the crawl made with torch.
    A pooling or prefix slip in QueryEncoder fails here."""
    np = pytest.importorskip("numpy")
    from jobsearch.embeddings import Encoder, QueryEncoder

    try:
        torch_encoder = Encoder()
    except OSError:
        pytest.skip("torch model not downloaded")
    query_encoder = QueryEncoder()
    texts = [
        *QUERIES,
        "Köchin/Koch (m/w/d) – Ausbildung 2027! ﬁ ½ ①",
        "C++ & Python Werkstudent:in @ München 🚀 日本語 العربية 🧬",  # 🧬: <unk>
        "Fachinformatiker " * 400,  # past the 512-token cut-off
    ]
    for text in texts:
        assert (
            query_encoder.token_ids(text)
            == torch_encoder.model.tokenizer(text, truncation=True, max_length=512)["input_ids"]
        )
    int8 = np.array([query_encoder.query(q) for q in QUERIES])
    fp32 = np.array([torch_encoder.query(q) for q in QUERIES])
    passages = np.array(torch_encoder.encode(PASSAGES, settings().embedding_passage_prefix))
    assert (int8 * fp32).sum(axis=1).min() > 0.98
    assert ((int8 @ passages.T).argmax(axis=1) == [0, 1, 2]).all()
    assert ((fp32 @ passages.T).argmax(axis=1) == [0, 1, 2]).all()
