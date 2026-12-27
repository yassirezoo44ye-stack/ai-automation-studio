"""Learned super-resolution with Real-ESRGAN (BSD-3-Clause) on ONNX Runtime.

Flow does not need PyTorch for this: ``load_checkpoint`` reads the official
``realesr-general-x4v3.pth`` with a restricted unpickler that only rebuilds
plain tensors (any other object in the file is refused), and ``build_onnx``
writes the SRVGGNetCompact network as an ONNX graph. The converted model is
cached next to the weights and run with ONNX Runtime on CPU or GPU.

Speed on CPU is roughly a second per small frame, so the pipeline uses it on
keyframes (where a generator produced fewer pixels than the shot needs), not
on every video frame. Whole-video enhancement belongs on a GPU worker.
"""
from __future__ import annotations

import pickle
import zipfile
from collections import OrderedDict
from importlib.util import find_spec
from pathlib import Path
from typing import Any

import numpy as np

from app.cinema.model_lab import get_model, model_dir

SCALE = 4
_DTYPES = {"FloatStorage": np.float32, "HalfStorage": np.float16, "DoubleStorage": np.float64,
           "LongStorage": np.int64, "IntStorage": np.int32}
_SESSION = None


class _StorageType:
    def __init__(self, name: str):
        self.dtype = _DTYPES[name]


def _rebuild_tensor(storage, offset, size, stride, *_):
    flat = storage
    if not size:
        return flat[offset:offset + 1].reshape(())
    item = flat.itemsize
    return np.lib.stride_tricks.as_strided(flat[offset:], shape=tuple(size),
                                           strides=tuple(s * item for s in stride)).copy()


def load_checkpoint(path: Path) -> dict[str, np.ndarray]:
    """Read a PyTorch zip checkpoint into NumPy arrays without importing torch."""
    zf = zipfile.ZipFile(path)
    names = zf.namelist()
    root = names[0].split("/")[0]

    class Restricted(pickle.Unpickler):
        def find_class(self, module, name):
            if module == "torch._utils" and name == "_rebuild_tensor_v2":
                return _rebuild_tensor
            if module == "torch" and name in _DTYPES:
                return _StorageType(name)
            if module == "collections" and name == "OrderedDict":
                return OrderedDict
            raise pickle.UnpicklingError(f"refusing to load {module}.{name}")

        def persistent_load(self, pid):
            kind, storage_type, key, _location, _numel = pid
            if kind != "storage":
                raise pickle.UnpicklingError("unexpected persistent id")
            return np.frombuffer(zf.read(f"{root}/data/{key}"), dtype=storage_type.dtype)

    with zf.open(f"{root}/data.pkl") as handle:
        obj = Restricted(handle).load()
    if isinstance(obj, dict) and "params" in obj:
        obj = obj["params"]
    return {k: np.asarray(v, dtype=np.float32) for k, v in obj.items()}


def build_onnx(state: dict[str, Any], out: Path) -> Path:
    """SRVGGNetCompact: conv → (PReLU, conv)* → pixel shuffle ×4, plus nearest-upsampled input."""
    import onnx  # noqa: PLC0415
    from onnx import TensorProto, helper, numpy_helper  # noqa: PLC0415

    convs = sorted({int(k.split(".")[1]) for k in state if k.startswith("body.") and k.endswith(".weight")
                    and state[k].ndim == 4})
    prelus = {int(k.split(".")[1]) for k in state if k.startswith("body.") and state[k].ndim == 1
              and k.endswith(".weight")}
    nodes, inits = [], []
    x = "input"
    for idx in sorted(set(convs) | prelus):
        w = state[f"body.{idx}.weight"]
        if idx in prelus:
            slope = f"p{idx}"
            inits.append(numpy_helper.from_array(w.reshape(1, -1, 1, 1), slope))
            nodes.append(helper.make_node("PRelu", [x, slope], [f"y{idx}"]))
        else:
            inits.append(numpy_helper.from_array(w, f"w{idx}"))
            inits.append(numpy_helper.from_array(state[f"body.{idx}.bias"], f"b{idx}"))
            nodes.append(helper.make_node("Conv", [x, f"w{idx}", f"b{idx}"], [f"y{idx}"], pads=[1, 1, 1, 1]))
        x = f"y{idx}"
    nodes.append(helper.make_node("DepthToSpace", [x], ["shuffled"], blocksize=SCALE, mode="CRD"))
    inits.append(numpy_helper.from_array(np.array([1, 1, SCALE, SCALE], np.float32), "scales"))
    nodes.append(helper.make_node("Resize", ["input", "", "scales"], ["base"], mode="nearest"))
    nodes.append(helper.make_node("Add", ["shuffled", "base"], ["output"]))
    graph = helper.make_graph(
        nodes, "realesr_general_x4v3",
        [helper.make_tensor_value_info("input", TensorProto.FLOAT, [1, 3, None, None])],
        [helper.make_tensor_value_info("output", TensorProto.FLOAT, [1, 3, None, None])], inits)
    model = helper.make_model(graph, opset_imports=[helper.make_opsetid("", 17)], producer_name="flow",
                              ir_version=8)   # readable by every ONNX Runtime since 1.10
    onnx.checker.check_model(model)
    out.parent.mkdir(parents=True, exist_ok=True)
    onnx.save(model, str(out))
    return out


def model_path() -> Path | None:
    """ONNX model path, converting the official weights once if needed."""
    spec = get_model("real-esrgan-general-x4v3")
    if spec is None:
        return None
    onnx_path = model_dir() / "realesr-general-x4v3.onnx"
    if onnx_path.exists():
        return onnx_path
    pth = model_dir() / spec.weights
    if not pth.exists() or find_spec("onnx") is None:
        return None
    return build_onnx(load_checkpoint(pth), onnx_path)


def available() -> bool:
    return find_spec("onnxruntime") is not None and model_path() is not None


def upscale(image: np.ndarray, tile: int = 128) -> np.ndarray:
    """×4 super-resolution of an RGB uint8 image, tiled to bound memory."""
    global _SESSION
    import onnxruntime as ort  # noqa: PLC0415

    if _SESSION is None:
        path = model_path()
        if path is None:
            raise RuntimeError("Real-ESRGAN model is not installed")
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 2
        opts.enable_cpu_mem_arena = opts.enable_mem_pattern = False   # tiles stay small; keep nothing
        _SESSION = ort.InferenceSession(str(path), opts, providers=["CPUExecutionProvider"])
    h, w = image.shape[:2]
    out = np.zeros((h * SCALE, w * SCALE, 3), np.uint8)
    pad = 8
    for y in range(0, h, tile):
        for x in range(0, w, tile):
            y0, x0 = max(0, y - pad), max(0, x - pad)
            y1, x1 = min(h, y + tile + pad), min(w, x + tile + pad)
            src = image[y0:y1, x0:x1].astype(np.float32).transpose(2, 0, 1)[None] / 255.0
            res = _SESSION.run(None, {"input": src})[0][0]
            ty, tx = (y - y0) * SCALE, (x - x0) * SCALE
            th, tw = min(tile, h - y) * SCALE, min(tile, w - x) * SCALE
            out[y * SCALE:y * SCALE + th, x * SCALE:x * SCALE + tw] = (
                np.clip(res[:, ty:ty + th, tx:tx + tw].transpose(1, 2, 0), 0, 1) * 255).round()
    return out
