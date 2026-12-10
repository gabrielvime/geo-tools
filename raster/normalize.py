import numpy as np
from type_aliases import ImageCHW, ImageHWC, ImageT


def winsorization_min_max(
    band: np.ndarray,
    values: tuple[float | np.ndarray, float | np.ndarray] | bool = False,
) -> np.ndarray | tuple[np.ndarray, np.ndarray]:
    """Applies channel-wise 1st-99th percentile winsorization and min-max scaling.

    Args:
        band: Input 2D (H, W) or 3D HWC (H, W, C) array.
        values: If True, returns the (p1, p99) bounds per channel without scaling.
            If False, computes bounds from `band` and scales to [0, 1].
            If a tuple of (low, high) bounds is passed, clips and scales using them.

    Returns:
        Tuple of (p1, p99) if `values` is True, otherwise the rescaled float32 array.
    """
    spatial_axes = (0, 1) if band.ndim >= 2 else None

    if isinstance(values, bool):
        p1, p99 = np.nanpercentile(band, [1, 99], axis=spatial_axes)
        if values:
            return (p1, p99)
        low, high = p1, p99
    else:
        low, high = values

    clipped_band = np.clip(band, low, high)
    denom = np.where((high - low) == 0, 1.0, high - low)
    rescaled_band = (clipped_band - low) / denom

    return rescaled_band.astype(np.float32)
    

def rad_scaling_10bit(image: ImageT, clip_physical: bool = True) -> ImageT:
    """Normalizes CBERS-4A WPM imagery (10-bit quantization) to [0.0, 1.0].

    Scales raw or pan-sharpened Digital Numbers (0-1023) by the sensor's
    radiometric ceiling without percentile clipping, preserving dynamic range
    across water bodies, forest canopy, dirt roads, and mining pits.

    Args:
        image: Input 3D array (HWC or CHW) with raw or fused DN values.
        clip_physical: If True, clips values outside the physical [0.0, 1.0]
            sensor bounds (e.g., negative ringing from pan-sharpening) and
            replaces NaNs with 0.0. Defaults to True.

    Returns:
        Normalized float32 array preserving the input layout (`ImageT`).
    """
    scaled = image.astype(np.float32) / 1023.0

    if clip_physical:
        scaled = np.nan_to_num(scaled, nan=0.0, posinf=1.0, neginf=0.0)
        scaled = np.clip(scaled, 0.0, 1.0)

    return scaled  # type: ignore[return-value]

def rad_scaling_sentinel2_c1(image: ImageT, clip_physical: bool = True) -> ImageT:
    """Normalizes Sentinel-2 Collection 1 L2A imagery to physical reflectance [0.0, 1.0].

    Applies the ESA Collection 1 radiometric scale (0.0001) and offset (-0.1,
    equivalent to BOA_ADD_OFFSET = -1000), aligning Sentinel-2 surface reflectance
    with the [0.0, 1.0] domain used by CBERS-4A and Landsat 9.

    Args:
        image: Input 3D array (HWC or CHW) with raw uint16/float32 DN values.
        clip_physical: If True, clips negative atmospheric over-corrections
            and saturated pixels to [0.0, 1.0]. Defaults to True.

    Returns:
        Normalized float32 array preserving the input layout (`ImageT`).
    """
    raw = image.astype(np.float32)

    # Na Collection 1 L2A, DN == 0 é NoData; refletância 0% real corresponde a DN == 1000
    valid_mask = np.isfinite(raw) & (raw > 0.0)
    scaled = np.where(valid_mask, (raw - 1000.0) * 0.0001, 0.0)

    if clip_physical:
        scaled = np.clip(scaled, 0.0, 1.0)

    return scaled.astype(np.float32)  # type: ignore[return-value]