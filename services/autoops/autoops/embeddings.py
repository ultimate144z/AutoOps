"""Run pinned sentence embeddings locally on the ONNX Runtime CPU provider."""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType

import numpy as np
import onnxruntime as ort
from tokenizers import Tokenizer


DIMENSIONS = 384
BATCH_SIZE = 16
MAX_TEXT_LENGTH = 12_000
DEFAULT_MODEL = "minilm"


@dataclass(frozen=True)
class EmbeddingModel:
    repository: str
    revision: str
    model_digest: str
    tokenizer_digest: str
    pooling: str
    query_prefix: str = ""


MODELS = MappingProxyType({
    "minilm": EmbeddingModel(
        "sentence-transformers/all-MiniLM-L6-v2", "1110a243fdf4706b3f48f1d95db1a4f5529b4d41",
        "6fd5d72fe4589f189f8ebc006442dbb529bb7ce38f8082112682524616046452",
        "be50c3628f2bf5bb5e3a7f17b1f74611b2561a3a27eeab05e5aa30f411572037", "mean",
    ),
    "bge": EmbeddingModel(
        "BAAI/bge-small-en-v1.5", "5c38ec7c405ec4b44b94cc5a9bb96e735b38267a",
        "828e1496d7fabb79cfa4dcd84fa38625c0d3d21da474a00f08db0f559940cf35",
        "d241a60d5e8f04cc1b2b3e9ef7a4921b27bf526d9f6050ab90f9267a1f9e5c66", "cls",
        "Represent this sentence for searching relevant passages: ",
    ),
})


def _verified_artifact(path: Path, digest: str, max_bytes: int) -> bytes:
    with path.open("rb") as stream:
        data = stream.read(max_bytes + 1)
    if len(data) > max_bytes or hashlib.sha256(data).hexdigest() != digest:
        raise ValueError(f"Embedding artifact failed verification: {path.name}")
    return data


class LocalEmbedder:
    def __init__(self, key: str, artifacts: Path) -> None:
        self.model = MODELS[key]
        self.key = key
        tokenizer = _verified_artifact(artifacts / "tokenizer.json", self.model.tokenizer_digest, 2 * 1024**2)
        self._tokenizer = Tokenizer.from_str(tokenizer.decode("utf-8"))
        pad_id = self._tokenizer.token_to_id("[PAD]")
        if pad_id is None:
            raise RuntimeError("Embedding tokenizer must identify the padding token")
        self._tokenizer.enable_truncation(max_length=256)
        self._tokenizer.enable_padding(pad_id=pad_id, pad_token="[PAD]")  # noqa: S106 - a tokenizer symbol

        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        options.inter_op_num_threads = 1
        model = _verified_artifact(artifacts / "model.onnx", self.model.model_digest, 140 * 1024**2)
        self._session = ort.InferenceSession(model, sess_options=options, providers=["CPUExecutionProvider"])
        self._inputs = {value.name for value in self._session.get_inputs()}
        names = {value.name for value in self._session.get_outputs()}
        if (
            not {"input_ids", "attention_mask"} <= self._inputs
            or self._inputs - {"input_ids", "attention_mask", "token_type_ids"}
            or "last_hidden_state" not in names
        ):
            raise RuntimeError("Embedding model has an unexpected ONNX interface")

    def passages(self, texts: Sequence[str]) -> list[list[float]]:
        if any(not isinstance(text, str) or not text.strip() or len(text) > MAX_TEXT_LENGTH for text in texts):
            raise ValueError("Embedding text must contain 1 to 12000 characters")
        return [
            vector for start in range(0, len(texts), BATCH_SIZE)
            for vector in self._encode(list(texts[start:start + BATCH_SIZE]))
        ]

    def query(self, text: str) -> list[float]:
        if not isinstance(text, str) or not text.strip() or len(text) > 1000:
            raise ValueError("Policy queries must contain 1 to 1000 characters")
        return self._encode([self.model.query_prefix + text])[0]

    def _encode(self, texts: list[str]) -> list[list[float]]:
        encoded = self._tokenizer.encode_batch(texts)
        mask = np.asarray([value.attention_mask for value in encoded], dtype=np.int64)
        inputs = {
            "input_ids": np.asarray([value.ids for value in encoded], dtype=np.int64),
            "attention_mask": mask,
        }
        if "token_type_ids" in self._inputs:
            inputs["token_type_ids"] = np.asarray([value.type_ids for value in encoded], dtype=np.int64)
        hidden, = self._session.run(["last_hidden_state"], inputs)
        if hidden.shape != (*mask.shape, DIMENSIONS):
            raise RuntimeError("Embedding model has an unexpected output shape")
        if self.model.pooling == "cls":
            pooled = hidden[:, 0, :]
        else:
            pooled = (hidden * mask[:, :, None]).sum(axis=1) / mask.sum(axis=1, keepdims=True)
        norms = np.linalg.norm(pooled, axis=1, keepdims=True)
        if not np.isfinite(norms).all() or (norms == 0).any():
            raise RuntimeError("Embedding model returned a non-finite or zero vector")
        return (pooled / norms).tolist()
