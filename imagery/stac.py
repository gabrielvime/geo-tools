import rasterio
from rasterio.features import rasterize
from rasterio.enums import Resampling
import numpy as np
from shapely.geometry import shape
import time
import requests
import geopandas as gpd
from rasterio.windows import Window
import traceback

import shape.shape_tools, config
from raster import interpolate, validate, array_tools
from type_aliases import ImageHW
'''
Get imagery from a shape with optional polygon border overlay
'''

def getData(
        gdf: gpd.GeoDataFrame, 
        shapefile_name: str = None, 
        source: str = None, 
        timeframe: str = config.DATETIME, 
        resolution: int = config.RESOLUTION, 
        max_size: bool = config.MAX_SIZE,
        assets: list[str] = [], 
        verify: bool = True, 
        dec_read: int = 1, 
        getAll: bool = True,
        scene_id: str = None,
        pixel_size: float | None = None
    ):

    print(f'loading polygon...')
    
    bbox = gdf.total_bounds
    print(f'shape: {shapefile_name}')

    print(f'connecting to source...')


    items = []
    for attempt in range(5):
        try:
            if source == 'cbers':
                items = config.cbers(bbox=bbox, datetime=timeframe)
                break
            elif source == 'sentinel-2':
                items = config.sentinel2(bbox=bbox, datetime=timeframe)
                break
            elif source == 'landsat':
                items = config.landsat(bbox=bbox, datetime=timeframe)
                break
            else:
                raise ValueError(f"Unknown STAC source: '{source}'")
        except ValueError:
            raise
        except Exception as e:
            print(f'Server error (attempt {attempt + 1}/5): {e}')

            if attempt < 4:
                for i in range(60, 0, -1):
                    print(f'Waiting {i} seconds to try again...', end='\r', flush=True)
                    time.sleep(1)
            else:
                raise
        
    if not items:
        raise ValueError('No scenes obtained from given parameters.')


    print()
    print(f'getting scenes from:')
    print(f'SOURCE: {config.SOURCES.get(source)[0]}')
    print(f'COLLECTION: {items[0].collection_id}')
    print(f'DATE FRAME:{items[len(items) - 1].datetime.date()} to {items[0].datetime.date()}')
    print(f'SHAPE: {shapefile_name}')
    print()

    #print(f'\n max size = {max_size}')

    success = False
    results = []
    print(f'total scenes received: {len(items)}')
    if scene_id is not None:
        print(f"searching for {scene_id}...")
    else:
        print(f'processing fromm newest to oldest...')    
    items.sort(key=lambda x: x.datetime, reverse=True)
    
    for item in items:
        if scene_id is not None:
            if item.id != scene_id:
                continue
            print("SCENE FOUND.")

        stacked_bands = []
        window = None

        print(f'working in {item.datetime.date()}:\n')
        metadata = {
                    'DATE': item.datetime.date(), 
                    'ID': f'{item.id}',
                    'RESOLUTION': resolution,
                    }

        try:

            for band_key in assets:

                if band_key not in item.assets:
                    raise ValueError(f'band {band_key} not found')

                band_href = item.assets[band_key].href

                response = requests.head(band_href, allow_redirects=True, timeout=10)
                download_size = int(response.headers.get('Content-Length', 0))               

                with rasterio.open(band_href) as scene_data:
                    
                    gdf = gdf.to_crs(scene_data.crs)
                    scene_crs = scene_data.crs
                    print_getting_band = f'getting band {band_key}... '
                    print(f'{print_getting_band} (calculating scene bounds...)\033[K', end="", flush=True)
                    
                    window = shape.shape_tools.window(
                        gdf,
                        scene_data,
                        max_size=max_size,
                        size=resolution,
                        crs='EPSG:4326',
                        pixel_size=pixel_size,
                    )
                    transform = rasterio.windows.transform(window, scene_data.transform)
                    print(f'{print_getting_band} (DONE...)\033[K', end="", flush=True)
                    
                    # get band data
                    # generally comes as np.ndarray(nd.dtype(np.int16))

                    print(f'\r{print_getting_band} (Size to download: {download_size / (1024**2):.2f} MB)\033[K', end="", flush=True)

                    if dec_read > 1:
                        dec_height = int(window.height // dec_read) 
                        dec_width = int(window.width // dec_read)

                        band_array: ImageHW = scene_data.read(
                            1, 
                            window=window, 
                            out_shape=(dec_height, dec_width),
                            resampling=Resampling.bilinear,
                            masked=True,
                            out_dtype=np.float32,
                            ).filled(np.nan)
                    else:

                        band_array: ImageHW = scene_data.read(
                            1, 
                            window=window,
                            masked=True, 
                            out_dtype=np.float32
                            ).filled(np.nan)

                    # crops the imagery if dont want max_size
                    # max_size is intended for calculate global params
                    # or simply get thee whole imagery
                    if not max_size:

                        print(
                            f'\r{print_getting_band} (croping image)\033[K', 
                            end="", 
                            flush=True)

                        off_y: int = max(0, (band_array.shape[0] - resolution) // 2)
                        off_x: int = max(0, (band_array.shape[1] - resolution) // 2)
                        band_array = np.ascontiguousarray(array_tools.center_crop(band_array, resolution, resolution))               

                        if off_x > 0 or off_y > 0:
                            transform = rasterio.windows.transform(
                                Window(off_x, off_y, resolution, resolution), transform
                            )

                    print(
                        f'\r{print_getting_band} (verifing data integrity)\033[K', 
                        end="", 
                        flush=True) 

                    # calculates the no_data values
                    total_pixels: int = int(band_array.size)
                    total_nodata:int = int(np.isnan(band_array).sum())
                    no_data_percent: float = total_nodata / total_pixels

                    # if data integrity is compromissed but under threshold
                    # interpolates the no_data
                    # if is bigger just skips
                    # if is to getAll, then just save corrupted imagery
                    if (no_data_percent > 0.0) and not getAll:

                        if no_data_percent < 0.005:
                            print(f'\r{print_getting_band} (interpolating remaing invalid data)\033[K', end="", flush=True)
                            band_array = interpolate.fmm(image=band_array, grid=5, no_data=np.nan)

                        else:
                            print(f'\nscene integrity compromissed in {no_data_percent}...')
                            print(f'skipping...\n')

                            raise ValueError(f'Corrupted data.')          
                        
                    print(f"\r{print_getting_band} (DONE)\033[K")


                    stacked_bands.append(band_array)
            
            image = np.stack(stacked_bands)
            image = np.transpose(image, (1,2,0))

            out_meta = ({
                "driver": "GTiff",
                "count": len(assets),
                "height": image.shape[0],
                "width": image.shape[1],
                "transform": transform,
                "crs": scene_crs,
                "dtype": image.dtype.name,
                "nodata": np.nan
            })
                    
            
            # image validations
            
            if verify:
                print(f'checking cloud cover...')
                if not validate.cloud_filter(image, cloud_threshold=0.20, shadow_threshold=0.30) and not getAll:
                    print(f'cloud covered...')
                    print(f'skipping...')
                    continue

                if not validate.contrast_filter(image=image, threshold=0.1) and not getAll:
                    print('contrast filter')
                    print('skipping...')
                    continue

                if not validate.sharpness_filter(image=image, threshold=0.1) and not getAll:
                    print('sharpness filter')
                    print('skipping...')
                    continue

            # draw polygon
            if config.DRAW_POLYGON:
                print(f'drawing polygon...')
            
                image = shape.shape_tools.draw(
                    image, 
                    shape=gdf, 
                    transform=transform,
                    crs=gdf.crs
                    )
  
                
            # file saving
            print(f'saving data...')
            success = True

            if not getAll:
                return (image, out_meta, metadata)

            results.append((image, out_meta, metadata))
            print()
        
                
        except Exception as e:
            print(f"failed in {item.id}: {e}\n")
            traceback.print_exc()
            continue

    if not success:
        raise ValueError("error: no scene found")

    return results
