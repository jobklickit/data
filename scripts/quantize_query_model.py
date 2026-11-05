"""Write the int8 ONNX query model: python scripts/quantize_query_model.py MODEL REVISION OUT_DIR

The search API encodes queries with it (embeddings.QueryEncoder) and stays under 400 MB instead
of about 1 GB with torch. Quantizing needs about 3.5 GB, so it runs where images are built
(Dockerfile stage query-model, `make query-model`).
The output is byte-identical across runs.
"""

import shutil
import sys
from pathlib import Path

from huggingface_hub import hf_hub_download
from onnxruntime.quantization import QuantType, quantize_dynamic

model, revision, out = sys.argv[1], sys.argv[2], Path(sys.argv[3])
out.mkdir(parents=True, exist_ok=True)
# The pinned revision ships an fp32 ONNX export; int8 brings it from 448 MB to 112 MB.
quantize_dynamic(
    hf_hub_download(model, "onnx/model.onnx", revision=revision),
    out / "model.onnx",
    weight_type=QuantType.QInt8,
)
# The SentencePiece model, not tokenizer.json: same token IDs, 55 instead of 286 MB in RAM.
tokenizer = hf_hub_download(model, "onnx/sentencepiece.bpe.model", revision=revision)
shutil.copyfile(tokenizer, out / "sentencepiece.bpe.model")
# QueryEncoder refuses a model other than the configured one.
(out / "source").write_text(f"{model}@{revision}\n")
