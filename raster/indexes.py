import numpy as np

# Normalized Difference Vegetation Index
def ndvi(nir:np.float32, red:np.float32) -> np.float32:
    num = nir - red
    denom = nir + red
    return np.divide(
        num,
        denom,
        out=np.zeros_like(num, dtype=np.float32),
        where=(denom != 0)
        )

# Normalized Difference Water Index
def ndwi(green:np.float32, nir:np.float32) -> np.float32:
    num = green - nir
    denom = green + nir
    return np.divide(
        num,
        denom,
        out=np.zeros_like(num, dtype=np.float32),
        where=(denom != 0)
        )


# Modified Normalized Difference Water Index 
def mndwi(green, swir1):
    num = green - swir1
    denom = green + swir1
    return np.divide(
        num,
        denom,
        out=np.zeros_like(num, dtype=np.float32),
        where=(denom != 0)
    )

# Modified Bare Soil Index
def mbi(swir1, swir2, nir, factor=0.5):
    num = swir1 - swir2 - nir
    denom = swir1 + swir2 + nir
    ratio = np.divide(
        num,
        denom,
        out=np.zeros_like(num, dtype=np.float32),
        where=(denom != 0)
    )
    return np.where(denom == 0, np.float32(0.0), ratio + factor)

# Normalized Difference Red Edge Index 
def ndre(nir, red_edge):
    num = nir - red_edge
    denom = nir + red_edge
    return np.divide(
        num,
        denom,
        out=np.zeros_like(num, dtype=np.float32),
        where=(denom != 0)
    )


# Land Surface Temperature (Landsat 8)
def lst(dn:np.float32) -> np.float32:
    return (dn * 0.00341802) + 149
