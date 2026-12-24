"""The two local models: one turns text into a vector, the other scores a query and a text together. CPU only."""
from pathlib import Path

import numpy as np
import onnxruntime
from tokenizers import Padding, Tokenizer, Truncation

onnxruntime.disable_telemetry_events()  # version 1.32 sends usage data by default. The pod could not reach anyone anyway


def session(folder: Path) -> onnxruntime.InferenceSession:
    options = onnxruntime.SessionOptions()
    options.intra_op_num_threads = 2
    return onnxruntime.InferenceSession(folder / "model.onnx", options, providers=["CPUExecutionProvider"])


class Model:
    def __init__(self, folder: Path, max_tokens: int):
        self.tokenizer = Tokenizer.from_file(str(folder / "tokenizer.json")).compile()
        # Set here, because the file comes with its own limit, and text beyond it is dropped without a warning.
        self.options = {"truncation": Truncation(max_tokens), "padding": Padding()}
        self.session = session(folder)
        self.inputs = {i.name for i in self.session.get_inputs()}

    def run(self, batch: list) -> tuple[np.ndarray, np.ndarray]:
        encoded = self.tokenizer.encode_batch(batch, **self.options)
        arrays = {"input_ids": [e.ids for e in encoded], "attention_mask": [e.attention_mask for e in encoded],
                  "token_type_ids": [e.type_ids for e in encoded]}
        arrays = {k: np.array(v, dtype=np.int64) for k, v in arrays.items()}
        return self.session.run(None, {k: v for k, v in arrays.items() if k in self.inputs})[0], arrays["attention_mask"]


class Embedder(Model):
    """all-MiniLM-L6-v2: mean of the token vectors, scaled to length 1, so that cosine distance is all that counts."""
    SIZE = 384

    def __init__(self, folder: Path):
        super().__init__(folder, 256)

    def __call__(self, texts: list[str]) -> list[list[float]]:
        tokens, mask = self.run(texts)
        weights = mask[..., None].astype(np.float32)
        mean = (tokens * weights).sum(1) / weights.sum(1)
        return (mean / np.linalg.norm(mean, axis=1, keepdims=True)).tolist()


class Reranker(Model):
    """ms-marco-MiniLM-L6-v2, a cross-encoder: it reads query and text together. Slower, so only for a short list."""

    def __init__(self, folder: Path):
        super().__init__(folder, 512)

    def __call__(self, query: str, texts: list[str]) -> list[float]:
        scores, _ = self.run([(query, text) for text in texts])
        return scores[:, 0].tolist()
