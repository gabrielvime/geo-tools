import numpy as np
from scipy.ndimage import zoom
import cv2
import rasterio
from rasterio.warp import Resampling, reproject
from pathlib import Path

from type_aliases import ImageHW, ImageCHW, ImageHWC, ImageT,GSParams

def nndiffuse(ms_img, pan_img, ratio, sigma_intensity=15.0, sigma_spatial=None):
    """
    Nearest-Neighbor Diffusion-Based Pan-Sharpening (NNDiffuse) in NumPy.
    
    Parameters:
    ms_img : ndarray of shape (H_low, W_low, Bands)
        Low-resolution multispectral image.
    pan_img : ndarray of shape (H_high, W_high)
        High-resolution panchromatic image.
    ratio : int
        The integer pixel size ratio between low and high resolution (e.g., 2, 4).
    sigma_intensity : float
        Intensity smoothness factor (σ). Controls similarity sensitivity.
    sigma_spatial : float, optional
        Spatial smoothness factor (σs). Defaults to ratio * 0.62.
        
    Returns:
    --------
    fused_img : ndarray of shape (H_high, W_high, Bands)
        High-resolution pan-sharpened image.
    """
    if sigma_spatial is None:
        sigma_spatial = ratio * 0.62  # Standard ENVI baseline

        if sigma_intensity is None or sigma_intensity == 15.0:
            sigma_intensity = np.std(pan_img) * 0.5 
            if sigma_intensity < 1.0: 
                sigma_intensity = 15.0
        
    h_high, w_high = pan_img.shape
    bands = ms_img.shape[2]
    
    # 1. Upsample MS image to match the PAN matrix dimensions via nearest neighbor
    # (Replicates the structural neighbor blocks/superpixels layout)
    ms_upsampled = zoom(ms_img, (ratio, ratio, 1), order=0)
    
    # Crop or pad to match the precise PAN dimensions if edge rounding happens
    ms_upsampled = ms_upsampled[:h_high, :w_high, :]
    
    # 2. Derive a low-resolution representation of PAN to compute delta shifts
    # Downsample via local block averaging, then upsample back smoothly
    pan_low = zoom(zoom(pan_img, 1/ratio, order=1), ratio, order=1)[:h_high, :w_high]
    pan_diff = pan_img - pan_low

    # 3. Calculate neighborhood diffusion weights using an 8-neighbor window (plus center)
    offsets = [-1, 0, 1]
    weight_stack = []
    spectrum_stack = []
    
    for di in offsets:
        for dj in offsets:
            # Shift the underlying structural array to vectorise neighbor calculation
            pan_shifted = np.roll(np.roll(pan_img, shift=-di, axis=0), shift=-dj, axis=1)
            ms_shifted = np.roll(np.roll(ms_upsampled, shift=-di, axis=0), shift=-dj, axis=1)
            
            # Spatial distance
            dist_sq = di**2 + dj**2
            
            # Diffusion equation weight: similarity * closeness
            spatial_term = np.exp(-dist_sq / (2 * (sigma_spatial ** 2)))
            intensity_term = np.exp(-((pan_img - pan_shifted) ** 2) / (2 * (sigma_intensity ** 2)))
            
            weight = spatial_term * intensity_term
            
            weight_stack.append(weight)
            spectrum_stack.append(ms_shifted)
            
    # Convert lists to high-dimensional tensors for seamless vectorization
    weights = np.stack(weight_stack, axis=-1)  # Shape: (H, W, 9)
    spectra = np.stack(spectrum_stack, axis=-2) # Shape: (H, W, 9, Bands)
    
    # Normalize the local weights across the 9 neighbor nodes
    weight_sum = np.sum(weights, axis=-1, keepdims=True)
    normalized_weights = weights / (weight_sum + 1e-8)
    
    # 4. Mix the local spatial features back into the multi-band spectrum
    # Dynamic blending utilizing broadcasting matrix rules
    fused_base = np.sum(spectra * normalized_weights[..., np.newaxis], axis=-2)
    #fused_base = np.sum(np.dot(spectra, normalized_weights[..., np.newaxis]), axis=-2)
    
    # Inject high-frequency detail scaling factor from the Panchromatic channel
    fused_img = np.zeros_like(ms_upsampled, dtype=np.float32)
    for b in range(bands):
        fused_img[..., b] = fused_base[..., b] + pan_diff
        
    return np.clip(fused_img, 0, np.max(ms_img))


def gsa(
    pan: np.ndarray[tuple[int, int], np.dtype[np.float32]], 
    ms: np.ndarray[tuple[int, int, int], np.dtype[np.float32]],
    param: dict[str, np.float32] | None = None,
    clip_max:np.dtype[np.float32] | None = None
    ) -> tuple[np.ndarray[tuple[int, int, int], np.dtype[np.float32]], dict[str, np.float32]]:
    """Applies Gram-Schmidt Adaptive (GSA) for Pan-Sharpening.     

    Receives a Multispectral imagery and a pan imagery, uses the GSA algothim to pansharpen,
    if params are provided uses them, else calculate each one.
    returms the sharpened imagery and the parameters for reusability.
    
    Args:
        pan:   
            pan imagery in [H, W] format (no chanel).
        ms:
            multispectral imagery in [H, W, C] format (chanel last).
        param:
            paremeters of the regression, if provided they will be used, else them will be calculate.
    
    Returns:
        A tuple cointaing the pansharpened imagery and the parameters .

    Raises:
        ValueError: if the bands are not in the correct shape.


    """

    if pan.ndim != 2: raise ValueError(f"Incorrect {pan.shape} PAN shape, must be (H, W).")
    if ms.ndim != 3: raise ValueError(f"Incorrect {ms.shape} MS shape, must be (H, W , C).")

    H, W = pan.shape
    h, w, num_bands = ms.shape

    # MS upsampling using cubic interpolation
    if (h, w) != (H, W):
        ms_up = cv2.resize(ms, (W, H), interpolation=cv2.INTER_CUBIC)
    else:
        ms_up = ms.copy()

    ms_flat = ms_up.reshape(-1, num_bands)
    pan_flat = pan.ravel()

    # add 1s for linear equation bias
    X = np.hstack([ms_flat, np.ones((ms_flat.shape[0], 1))])

    if param is None:

        print(f'calculating params...')
        # regression: W = (X^T X)^-1 X^T Y
        weights, _, _, _ = np.linalg.lstsq(X, pan_flat, rcond=None)
        pan_sim_flat = X @ weights

        # Histogram Matching params
        mean_sim, std_sim = np.mean(pan_sim_flat), np.std(pan_sim_flat)
        mean_pan, std_pan = np.mean(pan_flat), np.std(pan_flat)
        if std_pan == 0: std_pan = 1.0 

        # (g_i) injection weights
        var_pan_sim = np.var(pan_sim_flat)
        g_i_array = np.zeros(num_bands)
        
        for i in range(num_bands):
            cov_matrix = np.cov(ms_flat[:, i], pan_sim_flat)
            cov_val = cov_matrix[0, 1]
            g_i = cov_val / var_pan_sim if var_pan_sim != 0 else 0
            g_i_array[i] = np.clip(g_i, -3.0, 3.0) # Atenuação para evitar tom rosa

        param = {
            'weights': weights,
            'mean_sim': mean_sim,
            'std_sim': std_sim,
            'mean_pan': mean_pan,
            'std_pan': std_pan,
            'g_i': g_i_array
        }
    else:
        print(f'using provided params...')
        # loads param values
        weights = param['weights']
        mean_sim = param['mean_sim']
        std_sim = param['std_sim']
        mean_pan = param['mean_pan']
        std_pan = param['std_pan']
        g_i_array = param['g_i']
        
        # simulated pan
        pan_sim_flat = X @ weights



    # Histogram Matching in original PAN
    pan_matched = ((pan_flat - mean_pan) / std_pan) * std_sim + mean_sim

    # details extraction
    high_freq_details = pan_matched - pan_sim_flat

    # injecting in ms bands
    ms_sharpened_flat = np.zeros_like(ms_flat, dtype=np.float32)
    for i in range(num_bands):
        ms_sharpened_flat[:, i] = ms_flat[:, i] + (g_i_array[i] * high_freq_details)

    # clipping to avoid underflow / overflow
    if clip_max is None:
        clip_max = np.max(ms)
        
    ms_sharpened_flat = np.clip(ms_sharpened_flat, 0, clip_max)

    ms_sharpened = ms_sharpened_flat.reshape(H, W, num_bands)

    return ms_sharpened, param


def gram_schmidt(
    pan: ImageHW,
    ms: ImageHWC,
    weights: ImageT | None = None,
    clip_range: tuple[float, float] | None = None,
    params: GSParams | bool = False,
) -> ImageHWC | GSParams:
    """Perform classical Gram-Schmidt (GS) pan-sharpening.

    Simulates a low-resolution panchromatic band from the multispectral bands,
    applies forward Gram-Schmidt orthogonalization, replaces the first
    component with the histogram-matched high-resolution panchromatic band,
    and performs the inverse transformation.

    Args:
        pan: High-resolution panchromatic image with shape (H, W).
        ms: Low-resolution multispectral image with shape (h, w, bands).
        weights: Optional spectral weights of shape (bands,) to simulate the
            low-resolution PAN. Defaults to equal weights (1 / bands). Ignored
            when `params` is a pre-computed tuple.
        clip_range: Optional (min, max) tuple to clip output values.
        params: Controls parameter calculation and reuse across scenes:
            - False: Computes statistics on the fly and returns the fused image.
            - True: Computes and returns only the statistical parameter tuple.
            - tuple: Uses pre-computed parameters to fuse the image and returns
              the fused image.

    Returns:
        Pan-sharpened multispectral image with shape (H, W, bands) and dtype
        float32, or a tuple of pre-computed GS parameters when `params=True`.

    Raises:
        ValueError: If array dimensions, weight shapes, or `params` are invalid.
    """
    if pan.ndim != 2:
        raise ValueError(f"Expected 2D PAN array (H, W), got shape {pan.shape}.")
    if ms.ndim != 3:
        raise ValueError(f"Expected 3D MS array (h, w, bands), got shape {ms.shape}.")

    if isinstance(params, bool):
        compute_params = True
        return_params_only = params
    elif isinstance(params, tuple):
        if len(params) != 7:
            raise ValueError(f"Expected 7 elements in `params`, got {len(params)}.")
        compute_params = False
        return_params_only = False
    else:
        raise ValueError("`params` must be a bool or a tuple of pre-computed GS parameters.")

    height, width = pan.shape
    ms_h, ms_w, num_bands = ms.shape

    if compute_params:
        if weights is None:
            weights = np.full(num_bands, 1.0 / num_bands, dtype=np.float32)
        elif weights.shape != (num_bands,):
            raise ValueError(f"Expected weights of shape ({num_bands},), got {weights.shape}.")
        else:
            weights = weights.astype(np.float32, copy=False)
    else:
        weights, sim_mean, ms_means, phi, pan_mean, pan_std, sim_std = params
        if (
            weights.shape != (num_bands,)
            or ms_means.shape != (num_bands,)
            or phi.shape != (num_bands + 1, num_bands + 1)
        ):
            raise ValueError(f"Pre-computed `params` do not match MS band count ({num_bands}).")

    if (ms_h, ms_w) != (height, width):
        ms_up = cv2.resize(ms, (width, height), interpolation=cv2.INTER_CUBIC)
        if ms_up.ndim == 2:
            ms_up = ms_up[:, :, np.newaxis]
    else:
        ms_up = ms.astype(np.float32, copy=False)

    num_pixels = height * width
    ms_flat = ms_up.reshape(num_pixels, num_bands).astype(np.float32, copy=False)
    pan_flat = pan.reshape(num_pixels).astype(np.float32, copy=False)

    # Simulate low-resolution PAN via weighted average (GS Mode 1)
    pan_sim = ms_flat @ weights

    # Forward Gram-Schmidt orthogonalization on mean-centered components
    gs = np.empty((num_pixels, num_bands + 1), dtype=np.float32)

    if compute_params:
        phi = np.zeros((num_bands + 1, num_bands + 1), dtype=np.float32)
        sim_mean = float(np.mean(pan_sim, dtype=np.float64))
        ms_means = np.mean(ms_flat, axis=0, dtype=np.float64).astype(np.float32)

        gs[:, 0] = pan_sim - sim_mean
        for b in range(1, num_bands + 1):
            gs[:, b] = ms_flat[:, b - 1] - ms_means[b - 1]
            for j in range(b):
                denom = float(np.dot(gs[:, j], gs[:, j]))
                if denom > 0.0:
                    phi[b, j] = float(np.dot(gs[:, b], gs[:, j])) / denom
                    gs[:, b] -= phi[b, j] * gs[:, j]

        pan_mean = float(np.mean(pan_flat, dtype=np.float64))
        pan_std = float(np.std(pan_flat, dtype=np.float64))
        sim_std = float(np.std(gs[:, 0], dtype=np.float64))

        if return_params_only:
            return (weights, sim_mean, ms_means, phi, pan_mean, pan_std, sim_std)
    else:
        gs[:, 0] = pan_sim - sim_mean
        for b in range(1, num_bands + 1):
            gs[:, b] = ms_flat[:, b - 1] - ms_means[b - 1]
            for j in range(b):
                gs[:, b] -= phi[b, j] * gs[:, j]

    # Substitute first component with histogram-matched high-resolution PAN
    if pan_std > 0.0:
        gs[:, 0] = ((pan_flat - pan_mean) / pan_std) * sim_std
    else:
        gs[:, 0] = 0.0

    # Inverse Gram-Schmidt transformation
    sharpened_flat = np.empty((num_pixels, num_bands), dtype=np.float32)
    for b in range(1, num_bands + 1):
        band = gs[:, b] + ms_means[b - 1]
        for j in range(b):
            band += phi[b, j] * gs[:, j]
        sharpened_flat[:, b - 1] = band

    if clip_range is not None:
        np.clip(sharpened_flat, clip_range[0], clip_range[1], out=sharpened_flat)

    return sharpened_flat.reshape(height, width, num_bands)


def save_gs_params(
    filepath: str | Path, 
    params: GSParams,
    reference: str
) -> None:

    weights, sim_mean, ms_means, phi, pan_mean, pan_std, sim_std = params
    print(f'saved Gram-Schmidt parameters from {reference}.')
    np.savez(
        filepath,
        reference=reference,
        weights=weights,
        sim_mean=np.array(sim_mean, dtype=np.float64),
        ms_means=ms_means,
        phi=phi,
        pan_mean=np.array(pan_mean, dtype=np.float64),
        pan_std=np.array(pan_std, dtype=np.float64),
        sim_std=np.array(sim_std, dtype=np.float64),
    )


def load_gs_params(filepath: str | Path) -> GSParams:
    with np.load(filepath) as data:
        print(f'loaded Gram-Schmidt parameters from {data["reference"]}.')
        return (
            data["weights"].astype(np.float32),
            float(data["sim_mean"]),
            data["ms_means"].astype(np.float32),
            data["phi"].astype(np.float32),
            float(data["pan_mean"]),
            float(data["pan_std"]),
            float(data["sim_std"]),
        )


def gram_schmidt_float64(
    pan: np.ndarray,
    ms: np.ndarray,
    valid_mask: np.ndarray | None = None,
    weights: np.ndarray | None = None,
    clip_range: tuple[float, float] | None = None,
) -> tuple[np.ndarray, dict[str, object]]:
    """Classical Gram-Schmidt (Mode 1) pan-sharpening in float64 excluding invalid pixels.

    Follows the AmazonMining-CrossSensor pilot specification (§7.2–§7.4):
      - Simulated PAN: ``Ps = sum_b w_b * M_b`` (uniform ``1 / C`` by default).
      - All statistics computed strictly over valid pixels ``K`` in float64 with ``ddof=0``.
      - Rejects degenerate PAN or simulated PAN (``sigma <= 1e-8 * max(1, max_abs)``)
        with ``ValueError("GS_DEGENERATE_PAN: ...")``.
      - Computes lower-triangular 5x5 ``phi`` matrix (diagonal and upper strictly zero),
        substitutes only ``G0`` with histogram-matched ``Pa - mu_s``, and reconstructs.
      - Validates both identity reconstruction (without replacing ``G0``) and equivalence
        to the gain formulation ``F_b = M_b + cov(M_b, Ps)/var(Ps) * (Pa - Ps)`` within
        ``1e-8 * max(1, max_abs_input)``.
      - Invalid pixels are preserved as ``np.nan`` in the returned float64 array.

    Args:
        pan: High-resolution panchromatic array of shape ``(H, W)``.
        ms: Multispectral array of shape ``(h, w, C)`` aligned to ``pan`` (or upsampled
            via bicubic interpolation if shapes differ).
        valid_mask: Optional boolean mask of shape ``(H, W)`` where True marks valid
            pixels ``K`` included in statistics.
        weights: Optional 1D spectral weights of shape ``(C,)`` summing to 1.0.
        clip_range: Optional ``(min_val, max_val)`` tuple to clip output values.

    Returns:
        Tuple ``(fused_hwc_float64, stats_dict)``.

    Raises:
        ValueError: On invalid shapes, zero valid pixels, degenerate PAN/Ps
            (``GS_DEGENERATE_PAN``), or mathematical validation failure
            (``GS_INVERSE_ERROR``).
    """
    if pan.ndim != 2:
        raise ValueError(f"Expected 2D PAN array (H, W), got shape {pan.shape}.")
    if ms.ndim != 3:
        raise ValueError(f"Expected 3D MS array (h, w, C), got shape {ms.shape}.")

    height, width = pan.shape
    ms_h, ms_w, num_bands = ms.shape

    if weights is None:
        w_vec = np.full(num_bands, 1.0 / num_bands, dtype=np.float64)
    else:
        w_vec = np.asarray(weights, dtype=np.float64)
        if w_vec.shape != (num_bands,):
            raise ValueError(f"Expected weights shape ({num_bands},), got {w_vec.shape}.")
        if abs(float(np.sum(w_vec)) - 1.0) > 1e-6:
            raise ValueError(f"Gram-Schmidt weights must sum to 1.0, got {np.sum(w_vec)}.")

    if (ms_h, ms_w) != (height, width):
        ms_up = cv2.resize(
            ms.astype(np.float32, copy=False),
            (width, height),
            interpolation=cv2.INTER_CUBIC,
        )
        if ms_up.ndim == 2:
            ms_up = ms_up[:, :, np.newaxis]
    else:
        ms_up = ms

    pan64 = pan.astype(np.float64, copy=False)
    ms64 = ms_up.astype(np.float64, copy=False)

    finite_mask = np.isfinite(pan64) & np.all(np.isfinite(ms64), axis=-1)
    if valid_mask is not None:
        if valid_mask.shape != (height, width):
            raise ValueError(
                f"valid_mask shape {valid_mask.shape} does not match PAN {(height, width)}."
            )
        effective_valid = finite_mask & valid_mask.astype(bool, copy=False)
    else:
        effective_valid = finite_mask

    valid_count = int(np.count_nonzero(effective_valid))
    total_pixels = int(height * width)
    if valid_count == 0:
        raise ValueError("GS_DEGENERATE_PAN: zero valid pixels in common support K.")

    ms_valid = ms64[effective_valid]  # (N_valid, C)
    pan_valid = pan64[effective_valid]  # (N_valid,)

    pan_sim = ms_valid @ w_vec
    sim_mean = float(np.mean(pan_sim, dtype=np.float64))
    sim_std = float(np.std(pan_sim, ddof=0, dtype=np.float64))
    pan_mean = float(np.mean(pan_valid, dtype=np.float64))
    pan_std = float(np.std(pan_valid, ddof=0, dtype=np.float64))
    ms_means = np.mean(ms_valid, axis=0, dtype=np.float64)

    pan_scale = max(1.0, float(np.max(np.abs(pan_valid))))
    sim_scale = max(1.0, float(np.max(np.abs(pan_sim))))
    if pan_std <= 1e-8 * pan_scale or not np.isfinite(pan_std):
        raise ValueError(
            f"GS_DEGENERATE_PAN: PAN std ({pan_std:.3e}) <= threshold ({1e-8 * pan_scale:.3e})."
        )
    if sim_std <= 1e-8 * sim_scale or not np.isfinite(sim_std):
        raise ValueError(
            f"GS_DEGENERATE_PAN: simulated PAN std ({sim_std:.3e}) <= threshold ({1e-8 * sim_scale:.3e})."
        )

    # Forward Gram-Schmidt orthogonalization over K (lower-triangular phi).
    gs = np.empty((valid_count, num_bands + 1), dtype=np.float64)
    phi = np.zeros((num_bands + 1, num_bands + 1), dtype=np.float64)
    degenerate_components: list[int] = []

    gs[:, 0] = pan_sim - sim_mean
    var_g0 = float(np.mean(gs[:, 0] ** 2, dtype=np.float64))

    for b in range(1, num_bands + 1):
        centered = ms_valid[:, b - 1] - ms_means[b - 1]
        comp = centered.copy()
        for k in range(b):
            denom = float(np.mean(gs[:, k] ** 2, dtype=np.float64))
            ref_var = max(1.0, float(np.mean(centered**2, dtype=np.float64)))
            if denom <= 1e-18 * ref_var:
                if k not in degenerate_components:
                    degenerate_components.append(k)
                phi[b, k] = 0.0
                continue
            phi[b, k] = float(np.mean(centered * gs[:, k], dtype=np.float64)) / denom
            comp -= phi[b, k] * gs[:, k]
        gs[:, b] = comp

    # Identity inverse check (without replacing G0).
    reconstructed_identity = np.empty((valid_count, num_bands), dtype=np.float64)
    for b in range(1, num_bands + 1):
        band = ms_means[b - 1] + gs[:, b]
        for k in range(b):
            band = band + phi[b, k] * gs[:, k]
        reconstructed_identity[:, b - 1] = band

    max_abs_input = max(1.0, float(np.max(np.abs(ms_valid))), float(np.max(np.abs(pan_valid))))
    tol = 1e-8 * max_abs_input
    inverse_max_abs_error = float(np.max(np.abs(reconstructed_identity - ms_valid)))
    if not np.isfinite(inverse_max_abs_error) or inverse_max_abs_error > tol:
        raise ValueError(
            f"GS_INVERSE_ERROR: identity reconstruction error {inverse_max_abs_error:.3e} > {tol:.3e}."
        )

    # Histogram-matched PAN substitution (G0' = Pa - mu_s; G1..G4 unchanged).
    g0_replaced = (pan_valid - pan_mean) * (sim_std / pan_std)
    fused_classical = np.empty((valid_count, num_bands), dtype=np.float64)
    for b in range(1, num_bands + 1):
        band = ms_means[b - 1] + gs[:, b] + phi[b, 0] * g0_replaced
        for k in range(1, b):
            band = band + phi[b, k] * gs[:, k]
        fused_classical[:, b - 1] = band

    # Equivalent gain formulation: F_b = M_b + (cov(M_b, Ps) / var(Ps)) * (Pa - Ps).
    pa_minus_ps = (g0_replaced + sim_mean) - pan_sim
    gains = np.empty(num_bands, dtype=np.float64)
    fused_gain = np.empty((valid_count, num_bands), dtype=np.float64)
    for b in range(num_bands):
        cov_b = float(np.mean((ms_valid[:, b] - ms_means[b]) * gs[:, 0], dtype=np.float64))
        gains[b] = cov_b / var_g0
        fused_gain[:, b] = ms_valid[:, b] + gains[b] * pa_minus_ps

    equivalence_max_abs_error = float(np.max(np.abs(fused_classical - fused_gain)))
    if not np.isfinite(equivalence_max_abs_error) or equivalence_max_abs_error > tol:
        raise ValueError(
            f"GS_INVERSE_ERROR: gain-form equivalence error {equivalence_max_abs_error:.3e} > {tol:.3e}."
        )

    # Use gain formulation when degenerate interior components exist for maximum numerical stability.
    fused_valid = fused_gain if degenerate_components else fused_classical
    if not np.all(np.isfinite(fused_valid)):
        raise ValueError("NONFINITE_OUTPUT: Gram-Schmidt produced non-finite values over K.")

    if clip_range is not None:
        np.clip(fused_valid, clip_range[0], clip_range[1], out=fused_valid)

    fused = np.full((height, width, num_bands), np.nan, dtype=np.float64)
    fused[effective_valid] = fused_valid

    stats: dict[str, object] = {
        "method": "gram_schmidt_mode1_float64",
        "gs_weights": w_vec.tolist(),
        "gs_sim_mean": sim_mean,
        "gs_sim_std": sim_std,
        "gs_ms_means": ms_means.tolist(),
        "gs_phi": phi.tolist(),
        "gs_pan_mean": pan_mean,
        "gs_pan_std": pan_std,
        "gs_valid_pixel_count": valid_count,
        "gs_valid_fraction": valid_count / total_pixels,
        "gs_gains": gains.tolist(),
        "gs_inverse_max_abs_error": inverse_max_abs_error,
        "gs_equivalence_max_abs_error": equivalence_max_abs_error,
        "gs_degenerate_components": degenerate_components,
        "gs_status": "PASS",
    }
    return fused, stats


def compute_spectral_consistency(
    fused_chw: np.ndarray,
    ref_8m_chw: np.ndarray,
    fused_valid_hw: np.ndarray,
    ref_valid_hw: np.ndarray,
    *,
    scale_ratio: int = 4,
) -> dict[str, object]:
    """Computes degraded-scale SAM (deg), ERGAS, and per-band RMSE (§7.5).

    Degrades the fused 2 m image to 8 m via exact ``scale_ratio x scale_ratio``
    area averaging (excluding any 8 m cell whose 16 sub-pixels are not all valid)
    and compares strictly over the intersection with ``ref_valid_hw``.
    """
    c, h, w = fused_chw.shape
    h_low, w_low = h // scale_ratio, w // scale_ratio
    if ref_8m_chw.shape != (c, h_low, w_low):
        raise ValueError(
            f"Reference shape {ref_8m_chw.shape} does not match degraded fused {(c, h_low, w_low)}."
        )

    valid_blocks = fused_valid_hw.reshape(h_low, scale_ratio, w_low, scale_ratio)
    all_sub_valid = np.all(valid_blocks, axis=(1, 3))
    common_valid = all_sub_valid & ref_valid_hw.astype(bool, copy=False)
    common_valid &= np.all(np.isfinite(ref_8m_chw), axis=0)

    fused_blocks = fused_chw.astype(np.float64, copy=False).reshape(
        c, h_low, scale_ratio, w_low, scale_ratio
    )
    degraded = np.mean(fused_blocks, axis=(2, 4))
    common_valid &= np.all(np.isfinite(degraded), axis=0)

    count = int(np.count_nonzero(common_valid))
    if count == 0:
        return {
            "gs_comparison_count": 0,
            "sam_mean_deg": None,
            "sam_median_deg": None,
            "ergas": None,
            "ergas_note": "No valid common 8 m comparison cells.",
            "rmse_per_band": [None] * c,
        }

    deg_v = degraded[:, common_valid]  # (C, N)
    ref_v = ref_8m_chw.astype(np.float64, copy=False)[:, common_valid]  # (C, N)

    rmse_per_band = [
        float(np.sqrt(np.mean((deg_v[b] - ref_v[b]) ** 2, dtype=np.float64)))
        for b in range(c)
    ]

    # Spectral Angle Mapper (SAM) in degrees excluding zero-norm vectors.
    dot = np.sum(deg_v * ref_v, axis=0)
    norm_deg = np.linalg.norm(deg_v, axis=0)
    norm_ref = np.linalg.norm(ref_v, axis=0)
    nonzero = (norm_deg > 1e-12) & (norm_ref > 1e-12)
    if np.any(nonzero):
        cos_theta = np.clip(dot[nonzero] / (norm_deg[nonzero] * norm_ref[nonzero]), -1.0, 1.0)
        angles_deg = np.degrees(np.arccos(cos_theta))
        sam_mean = float(np.mean(angles_deg))
        sam_median = float(np.median(angles_deg))
    else:
        sam_mean = None
        sam_median = None

    # ERGAS = 100 * (h_gsd / l_gsd) * sqrt(mean_b((RMSE_b / mean(ref_b))^2))
    ref_means = np.mean(ref_v, axis=1)
    if np.any(np.abs(ref_means) <= 1e-8):
        ergas = None
        ergas_note = "Reference band mean near zero; ERGAS undefined."
    else:
        rel_sq = [(rmse_per_band[b] / float(ref_means[b])) ** 2 for b in range(c)]
        ergas = float(100.0 * (1.0 / scale_ratio) * np.sqrt(np.mean(rel_sq)))
        ergas_note = None

    return {
        "gs_comparison_count": count,
        "sam_mean_deg": sam_mean,
        "sam_median_deg": sam_median,
        "ergas": ergas,
        "ergas_note": ergas_note,
        "rmse_per_band": rmse_per_band,
    }