from PIL.TiffImagePlugin import EXIFIFD
import config
from shape import shape_tools
from raster import normalize, array_tools
from imagery import stac
from type_aliases import ImageHWC, ImageT
import numpy as np
from rasterio.warp import Resampling, reproject

import os
import geopandas as gpd
from pathlib import Path
import rasterio
import csv
import time

def main(source: str = 'sentinel-2'):

    
    shapes_list: list[str] = os.listdir(config.SHAPE_PATH)
    
    if len(shapes_list) == 0:
        print("No files in 'shapefiles' directory.")
        print("Exiting...")
        return
    else:
        print(f'\n  {len(shapes_list)} FILES FOUND.\n')

    save_dir = './PA/SENTINEL-2'
    os.makedirs(save_dir, exist_ok=True)

    csv_metadata = {
                'NOME': None,
                'ID': None, 
                'PROCESSO': None, 
                'DATA': None, 
                'FASE': None, 
                'SUBSTANCIA': None, 
                'UF': None, 
                'BIOMA': None, 
                'USO': None,
                'PARTE': None,
                'SATELITE': None,
                'PANSHARPENING': None,
                'NORMALIZACAO': None,
                'ASSETS': None,
                'TAMANHO': None,
                'CLASSIFICACAO': 'UNCLASSIFIED'
            }
            
    # CSV FILE HEADERS
    headers = list(csv_metadata.keys())

    obtained_processes = []


    if not os.path.isfile(save_dir + '/metadata.csv'):
        print(f"\nNo CSV file found, writing new one.")
        with open(save_dir + '/metadata.csv', mode='w', encoding='utf-8', newline='') as csv_file:  
            csv_writer = csv.DictWriter(csv_file, fieldnames=headers)      
            csv_writer.writeheader()


    with open(save_dir + '/metadata.csv', mode="r", newline="", encoding="utf-8") as file:
        reader = csv.DictReader(file)
        for row in reader:
            obtained_processes.append(row["PROCESSO"])
    
    obtained_processes = set(obtained_processes)

    #print(f'Already obtained processes: {len(obtained_processes)}')

    # %% START
    for file in shapes_list:

        print("#############################################################")
        print(f'\n  WORKING IN {str(file)}\n')

        # get geoDATAFRAME
        gdf = shape_tools.gdf(config.SHAPE_PATH + '/' + file)  
        total_process = len(gdf)


        # iterate over geometries
        for idx, row in gdf.iterrows():

            print("\n------------------------------------------------------------------\n")
            processo = row['processo'] 
            print(f'\n  process {idx + 1}/{total_process}')
            print(f'\n  {idx} - id: {row['id']} - processo: {processo} \n')

            if processo in obtained_processes:
                print(f"Process already downloaded.\nSkipping...")
                continue

            polygon = row['geometry'].envelope

            csv_metadata['ID'] = row['id'] 
            csv_metadata['PROCESSO'] = processo
            csv_metadata['FASE'] = row['fase'] 
            csv_metadata['SUBSTANCIA'] = row['substancia']
            csv_metadata['UF'] = row['uf'] 
            csv_metadata['BIOMA'] = row['biomas']
            csv_metadata['USO'] = row['uso']
            csv_metadata['SATELITE'] = source
            
            data_frame = gpd.GeoDataFrame(geometry=[polygon], crs=gdf.crs)

            spatial_resolution = 10
            gdf_area:float = data_frame.to_crs("EPSG:10857").area[0] / 10000
            target_area:float = ( (config.RESOLUTION * spatial_resolution)  ** 2 ) / 10000

            if gdf_area < target_area:
                max_size = False
            else:
                max_size = True

            # %% SAVE METADATAS
            sentinel_assets = ['red', 'green', 'blue', 'nir']

            try:
                # gets global 10m imagery
                print(f'\ngetting global 10 imagery:\n')
                global_10m, meta_10m, metadatas = stac.getData(
                        gdf=data_frame   , 
                        shapefile_name="10m_bands", 
                        source=source, 
                        timeframe=config.DATETIME, 
                        resolution=config.RESOLUTION,
                        max_size=max_size, 
                        assets=sentinel_assets, 
                        verify=False, 
                        dec_read=1, 
                        getAll=False,
                        scene_id=None,
                        pixel_size=10
                        )
            except Exception as e:
                print(e)
                print("Skipping...")
                continue

            target_date = str(metadatas['DATE'])
            target_scene_id = metadatas['ID']

            print("\ngetting global 20m imagery...")
            try:
                # gets global 20m imagery
                print(f'\ngetting global imagery:\n')
                global_20m, meta_20m, _ = stac.getData(
                        gdf=data_frame   , 
                        shapefile_name="20m_bands", 
                        source=source, 
                        timeframe=target_date, 
                        resolution=int(config.RESOLUTION // 2),
                        max_size=max_size, 
                        assets=['swir16', 'swir22'], 
                        verify=False, 
                        dec_read=1, 
                        getAll=False,
                        scene_id=target_scene_id,
                        pixel_size=20
                        )
            except Exception as e:
                print(e)
                print("Skipping...")
                continue
            
            csv_metadata['ASSETS'] = ['red', 'green', 'blue', 'nir', 'swir16', 'swir22']
            csv_metadata['DATA'] = target_date
            
            h_10, w_10 = global_10m.shape[:2]
            global_20m_up = np.empty((h_10, w_10, global_20m.shape[2]), dtype=np.float32)

            for b in range(global_20m.shape[2]):
                reproject(
                    source=global_20m[:, :, b],
                    destination=global_20m_up[:, :, b],
                    src_transform=meta_20m["transform"],
                    src_crs=meta_20m["crs"],
                    dst_transform=meta_10m["transform"],
                    dst_crs=meta_10m["crs"],
                    resampling=Resampling.bilinear,
                )

            global_6bands = np.concatenate([global_10m, global_20m_up], axis=-1).astype(np.float32)

            global_10m_norm = normalize.rad_scaling_sentinel2_c1(image=global_6bands)

            csv_metadata['NORMALIZACAO'] = "rad_scaling"       
            

            # save metadata
            g_f_n_meta = meta_10m
            g_f_n_meta.update({
                'driver': 'GTiff',
                'count': min(global_10m_norm.shape),
                'height': global_10m_norm.shape[0],
                'width': global_10m_norm.shape[1]
            })

            print(f'scene area: {gdf_area}')
            print(f'target area: {target_area}')

            if gdf_area > target_area:
                print(f' dividing global imagery...')
                tiles:list[[tuple[ImageHWC, rasterio.Affine]]] = array_tools.divide(
                    image=global_10m_norm,
                    shape_file=data_frame,
                    transform=g_f_n_meta['transform'],
                    crs=g_f_n_meta['crs'],
                    tile_size=config.RESOLUTION,
                    overlap=128,
                    spatial_resolution=spatial_resolution
                    )
            else:
                tiles:list[ImageHWC] = [global_10m_norm]
        
            # %% CREATE DIRECTORIES

            total_parts: int = len(tiles)
            print(f'total parts: {total_parts}')
            scene_dir = Path(save_dir + '/UNCLASSIFIED/' + '/' + processo.replace('/', '-'))
            scene_dir.mkdir(parents=True, exist_ok=True)
    
            # %% SAVE LOOP

            for idx, tile_tuple in enumerate(tiles):

                print(f'\n STARTING FOR {idx + 1} OF {total_parts}\n')

                part: str = f'{idx + 1}-{total_parts}'
                csv_metadata['PARTE'] = part

                if isinstance(tile_tuple, tuple):
                    tile: ImageHWC
                    transform: rasterio.Affine
                    tile, transform = tile_tuple
                    
                    g_f_n_meta.update({
                        "height": tile.shape[0],
                        "width": tile.shape[1],
                        "transform": transform
                    })
                else:
                    tile: ImageHWC = tile_tuple
                  
                fused_name: str = f'{source}_{processo.replace('/', '-')}_{str(csv_metadata['DATA'])}_rad-scaling_{idx + 1}-{total_parts}.tiff'
                csv_metadata['NOME'] = fused_name
                csv_metadata['TAMANHO'] = tile.shape[0]

                print(f'\n saving geotiff as {fused_name}\n')
                # SAVE GEOTIFF FILE
                with rasterio.open(str(scene_dir) + '/' + fused_name, "w", **g_f_n_meta) as dest:
                    dest.write(tile[:,:, 0], 1)
                    dest.set_band_description(1, 'RED')
                    
                    dest.write(tile[:,:, 1], 2)
                    dest.set_band_description(2, 'GREEN')

                    dest.write(tile[:,:, 2], 3)
                    dest.set_band_description(3, 'BLUE')

                    dest.write(tile[:,:, 3], 4)
                    dest.set_band_description(4, 'NIR')

                    dest.write(tile[:,:, 4], 5)
                    dest.set_band_description(5, 'SWIR16')

                    dest.write(tile[:,:, 5], 6)
                    dest.set_band_description(6, 'SWIR22')
                
                print('\n writing csv file')
                # WRITES DATA TO CSV
                with open(save_dir + '/metadata.csv', mode='a', encoding='utf-8', newline='') as csv_file:
                    csv_writer = csv.DictWriter(csv_file, fieldnames=headers)

                    if csv_file.tell() == 0:
                        csv_writer.writeheader()

                    csv_writer.writerow(csv_metadata)
                print(f'saved part {part}')
                print()

            obtained_processes.add(processo)
            print('DONE')
            print("\n---------------------------------------------------------------_\n")