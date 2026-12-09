"""Vision namespace: imports are lazy so the brain stays light."""
__all__ = ["LetterboxTransform", "fovea_box_to_frame", "letterbox", "normalized_fovea", "VisionLifecycleService"]
def __getattr__(name):
    if name == "VisionLifecycleService":
        from .service import VisionLifecycleService
        return VisionLifecycleService
    if name in __all__:
        from . import preprocess
        return getattr(preprocess,name)
    raise AttributeError(name)
