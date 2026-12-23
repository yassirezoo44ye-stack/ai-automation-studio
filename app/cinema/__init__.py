"""Flow Native Video — Flow's own video production engine.

Idea → Script → Storyboard → Characters → Keyframes → Motion → Voice →
Editing → Quality review → Export, run by Flow itself with open-source tools.
Commercial video APIs are optional extras (see ``providers.py``), never the base.

The core modules import only the standard library, Pillow and NumPy at import
time. OpenCV, ONNX Runtime, PyTorch and Diffusers are optional and loaded
lazily; every engine reports honestly when a capability is unavailable.
"""
