import numpy as np

'''
Validations of data integrity
'''


def _to_brightness(image: np.ndarray) -> np.ndarray:
    """Computes 2D per-pixel mean brightness supporting 2D, CHW, and HWC arrays."""
    img_float = image.astype(np.float64, copy=False)
    if img_float.ndim == 2:
        return img_float
    if img_float.ndim != 3:
        raise ValueError(f"Expected 2D or 3D image, got shape {image.shape}.")

    is_chw = img_float.shape[0] < img_float.shape[1] and img_float.shape[0] < img_float.shape[2]
    channel_axis = 0 if is_chw else 2
    return np.nanmean(img_float, axis=channel_axis)


def cloud_filter(
    image,
    cloud_threshold=0.10,
    shadow_threshold=0.30,
    bright_max=200.0,
    bright_min=10.0,
):
    '''
    Calculates cloud and shadow percentages
    Validates if pass by thresholds
    '''
    bright = _to_brightness(image)
    total_pixel = bright.size

    px_cloud = np.count_nonzero(bright > bright_max)
    px_shadow = np.count_nonzero(bright < bright_min)

    cloud_pct = px_cloud / total_pixel
    shadow_pct = px_shadow / total_pixel

    if cloud_pct > cloud_threshold or shadow_pct > shadow_threshold:
        print(f'cloud: {cloud_pct} / shadow: {shadow_pct}')
        return False
    return True


def contrast_filter(image, threshold=0.1):
    bright = _to_brightness(image)

    contrast = np.nanstd(bright) / 100

    if contrast < threshold:
        print(f'contrast: {contrast}')
        return False
    return True


def sharpness_filter(image, threshold=0.1):
    bright = _to_brightness(image)

    gy, gx = np.gradient(bright)
    gnorm = np.sqrt(gx**2 + gy**2)

    sharpness = np.nanvar(gnorm) / 100

    if sharpness < threshold:
        print(f'sharpness: {sharpness}')
        return False
    return True


def dataIntegrity(image, no_data=0):
    '''
    Verify data integrity
    Images with no data
    '''
    total_pixels = image.size
    if total_pixels == 0:
        return 0.0

    if isinstance(no_data, float) and np.isnan(no_data):
        empty_pixels = int(np.isnan(image).sum())
    else:
        empty_pixels = int(np.count_nonzero(image == no_data))

    return empty_pixels / total_pixels