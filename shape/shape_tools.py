import geopandas as gpd
import os
import rasterio
from rasterio.features import rasterize
import numpy as np
from rasterio.warp import transform_bounds
from shapely.geometry import box
from shapely.ops import unary_union
from rasterio.windows import Window

import config
from type_aliases import ImageHW, ImageCHW, ImageHWC, ImageT

'''
ShapeFile functions
'''


def gdf(shape_file):
    '''
    Get GeoPandas GeoDataFrame in WGS84
    '''

    gdf = gpd.read_file(shape_file)

    if gdf.crs != "EPSG:4326":
        gdf = gdf.to_crs("EPSG:4326")
    
    return gdf


def draw(image, shape, transform, crs="EPSG:4326"):
    """
    Draw polygon shape with automatic array format detection.
    """


    # 1. Garante que as geometrias estejam no CRS correto da imagem
    shape = shape.to_crs(crs)
    boundaries = shape.geometry.boundary
    
    # 2. Aplica buffer se a linha for mais larga que 1px
    if config.POLYGON_WIDTH > 1:
        pixel_size = abs(transform.a)
        boundaries = boundaries.buffer(config.POLYGON_WIDTH * pixel_size)

    # 3. Define a cor RGB (valores de 0 a 255)
    colors = {
        'red': (255, 0, 0),
        'yellow': (255, 255, 0),
        'blue': (0, 0, 255)  # Corrigido de (255, 255, 255) para o azul real
    }
    rgb_color = colors.get(config.POLYGON_COLOR.lower(), (255, 0, 0))
    
    is_channels_first = image.shape[0] < 10

    if is_channels_first:
        mask_shape = (image.shape[1], image.shape[2])
    else:    
        mask_shape = (image.shape[0], image.shape[1])

    # 5. Cria máscara booleana rasterizando as geometrias
    polygon_mask = rasterize(
        shapes=boundaries,
        out_shape=mask_shape,
        transform=transform,
        fill=0,
        default_value=1,
        dtype=np.uint8,
        all_touched=True
    ) > 0

    # 6. Aplica a cor em cada banda do array RGB de acordo com o formato
    for band_idx in range(3):
        if is_channels_first:
            # Lógica STAC / Rasterio
            image[band_idx, polygon_mask] = rgb_color[band_idx]
        else:
            # Lógica Web Tiles / Numpy
            #image[:, :, band_idx][polygon_mask] = rgb_color[band_idx]
            image[polygon_mask, band_idx] = rgb_color[band_idx]
        
    return image


def window(
    shape: gpd.GeoDataFrame,
    src: rasterio.DatasetReader,
    max_size: bool = True,
    size: int = config.RESOLUTION,
    min_max: bool = False,
    crs: str = "EPSG:4326",
    pixel_size: float | None = None,
) -> Window | tuple[float, float, float, float]:
    """Returns a bounding Window (or min/max bounds) for a given GeoDataFrame.

    Aligns the input geometry to the raster's native CRS so ground dimensions
    are computed accurately in map units (meters), snapping to exact integer
    pixel dimensions when a fixed `size` is requested.
    """

    if shape.crs is None:
        shape = shape.set_crs(crs)
    if shape.crs != src.crs:
        shape = shape.to_crs(src.crs)

    res_x, res_y = src.res
    effective_pixel_size = float(pixel_size) if pixel_size is not None else float(res_x)

    minx, miny, maxx, maxy = shape.total_bounds
    width = maxx - minx
    height = maxy - miny

    cx = (minx + maxx) / 2.0
    cy = (miny + maxy) / 2.0

    if config.SQUARE:
        if max_size:
            side = max(width, height) * config.EXPAND_FACTOR
        else:
            side = size * effective_pixel_size * config.EXPAND_FACTOR

        exp_minx = cx - (side / 2.0)
        exp_maxx = cx + (side / 2.0)
        exp_miny = cy - (side / 2.0)
        exp_maxy = cy + (side / 2.0)
    else:
        if max_size:
            side = max(width, height) * config.EXPAND_FACTOR
            exp_minx = cx - (side / 2.0)
            exp_maxx = cx + (side / 2.0)
            exp_miny = cy - (side / 2.0)
            exp_maxy = cy + (side / 2.0)
        else:
            half_w = (width * config.EXPAND_FACTOR) / 2.0
            half_h = (height * config.EXPAND_FACTOR) / 2.0
            exp_minx = cx - half_w
            exp_maxx = cx + half_w
            exp_miny = cy - half_h
            exp_maxy = cy + half_h

    if min_max:
        if src.crs != crs:
            return transform_bounds(src.crs, crs, exp_minx, exp_miny, exp_maxx, exp_maxy)
        return exp_minx, exp_miny, exp_maxx, exp_maxy

    raw_win = rasterio.windows.from_bounds(
        exp_minx, exp_miny, exp_maxx, exp_maxy, src.transform
    )

    col_off = round(raw_win.col_off)
    row_off = round(raw_win.row_off)

    if not max_size and config.SQUARE:
        target_px = round(size * config.EXPAND_FACTOR)
        return Window(col_off=col_off, row_off=row_off, width=target_px, height=target_px)

    return Window(
        col_off=col_off,
        row_off=row_off,
        width=max(1, round(raw_win.width)),
        height=max(1, round(raw_win.height)),
    )

def divide(
    shape_file : gpd.GeoDataFrame,
    crs : str | rasterio.crs.CRS="EPSG:3857", 
    tile_size : int = config.RESOLUTION,
    overlap : int = int(config.RESOLUTION * 0.05), 
    spatial_resolution : float = 1
) -> list[gpd.GeoDataFrame]:
    """Divides an image or a GeoDataFrame into spatial tiles intersecting a target area.

        Generates a grid of GeoDataFrame bounding boxes intersecting the 
        shapefile geometries when no image is provided.

    Args:
        shape_file: GeoDataFrame defining the target region of interest.
        crs: Coordinate Reference System for spatial alignment. Defaults to "EPSG:3857".
        tile_size: Width and height of the output tiles in pixels. Defaults to config.RESOLUTION.
        overlap: Overlap between adjacent tiles in pixels. Defaults to 5% of config.RESOLUTION.
        spatial_resolution: Ground sampling distance (meters per pixel). Defaults to 1.0.

    Returns:
        A list of single-row GeoDataFrames.

    Raises:
        ValueError: If `overlap` >= `tile_size`.
    """
    if overlap >= tile_size:
        raise ValueError("Overlap must be strictly less than tile_size.")

    if shape_file.crs != crs:
        shape_file = shape_file.to_crs(crs)

    target_geometry = unary_union(shape_file.geometry)

    # Mode 2: Vector Grid Generation
    minx, miny, maxx, maxy = shape_file.total_bounds
    spatial_step = (tile_size - overlap) * spatial_resolution
    tile_ground_size = tile_size * spatial_resolution

    x_coords = np.arange(minx, maxx, spatial_step)
    y_coords = np.arange(miny, maxy, spatial_step)

    vector_tiles: list[gpd.GeoDataFrame] = []

    for x in x_coords:
        for y in y_coords:
            tile_bbox = box(x, y, x + tile_ground_size, y + tile_ground_size)

            if target_geometry.intersects(tile_bbox):
                tile_gdf = gpd.GeoDataFrame({"geometry": [tile_bbox]}, crs=crs)
                vector_tiles.append(tile_gdf)

    return vector_tiles