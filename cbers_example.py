import config
from shape import shape_tools
from raster import pansharpening, normalize, array_tools
from imagery import stac
from type_aliases import ImageCHW, ImageHW, ImageHWC, ImageT

import os
import gc
import geopandas as gpd
from pathlib import Path
import rasterio
import csv
import time

def main(fusion:str='gram-schmidt', normalization='rs_10bit'):

    source: str = 'cbers'
    shapes_list: list[str] = os.listdir(config.SHAPE_PATH)
    
    if len(shapes_list) == 0:
        print("No files in 'shapefiles' directory.")
        print("Exiting...")
        return
    else:
        print(f'\n  {len(shapes_list)} FILES FOUND.\n')

    save_dir = './PA/CBERS'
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

    print(f'Already obtained processes: {len(obtained_processes)}\n')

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


            spatial_resolution = 2
            gdf_area:float = data_frame.to_crs("EPSG:10857").area[0] / 10000
            target_area:float = ( (config.RESOLUTION * spatial_resolution)  ** 2 ) / 10000

            if gdf_area < target_area:
                max_size = False
            else:
                max_size = True

            # %% MS_IMAGERY

            try:
                # gets global imagery
                print(f'\ngetting global imagery:\n')
                global_imagery, ms_meta, metadatas = stac.getData(
                        gdf=data_frame   , 
                        shapefile_name="global", 
                        source='cbers', 
                        timeframe=config.DATETIME, 
                        resolution=int(config.RESOLUTION // 4),
                        max_size=max_size, 
                        assets=['BAND3', 'BAND2', 'BAND1', 'BAND4'], 
                        verify=False, 
                        dec_read=1, 
                        getAll=False,
                        scene_id=None,
                        pixel_size=8
                        )
            except Exception as e:
                print(e)
                print("Skipping...")
                continue
            
            print(f'\ngetting PAN:\n')

            target_date = str(metadatas['DATE'])
            csv_metadata['DATA'] = target_date

            # %% PAN_IMAGERY

            try:
                global_pan, temp_pan_meta, _ = stac.getData(
                        gdf=data_frame, 
                        shapefile_name="global_pan", 
                        source='cbers', 
                        timeframe=target_date, 
                        resolution=config.RESOLUTION, 
                        max_size=max_size,
                        assets=['BAND0'], 
                        verify=False, 
                        dec_read=1, 
                        getAll=False,
                        scene_id=metadatas['ID'],
                        pixel_size=2
                        )
            except Exception as e:
                print(e)
                continue

            # makes global pan 2D
            global_pan = global_pan[:, :, 0,]

            # t_ms, t_pan = ms_meta['transform'], temp_pan_meta['transform']
            # if abs(t_ms.c - t_pan.c) > 8 or abs(t_ms.f - t_pan.f) > 8:   # tolerância: 1 pixel da MS
            #     print('MS/PAN windows misaligned. Skipping...')
            #     exit()
            #     continue
            # else:
            #     print('MS/PAN windows aligned.')
            
            print(f'pansharpeenning...')
            
            # %% pansharpening

            if fusion == 'gsa':
                global_fused, _ = pansharpening.gsa(pan=global_pan, ms=global_imagery)
            elif fusion == 'gram-schmidt':
                global_fused = pansharpening.gram_schmidt(pan=global_pan, ms=global_imagery, params=False)

            
            csv_metadata['PANSHARPENING'] = fusion

            # %% NORMALIZATION

            print(f'normalizing...')

            if normalization == "w-min-max":
                global_fus_norm = normalize.winsorization_min_max(band=global_fused, values=False)
            
            elif normalization ==  "rs_10bit":
                global_fus_norm = normalize.rad_scaling_10bit(image=global_fused, clip_physical=True)

            csv_metadata['NORMALIZACAO'] = normalization       
            
            # %% SAVE METADATAS
            cbers_assets: list[str] = ['RED', 'GREEN', 'BLUE', 'NIR']
            csv_metadata['ASSETS'] = cbers_assets

            # save metadata
            g_f_n_meta = temp_pan_meta
            g_f_n_meta.update({
                'driver': 'GTiff',
                'count': min(global_fus_norm.shape),
                'height': global_fus_norm.shape[0],
                'width': global_fus_norm.shape[1]
            })

            print(f'cleaning residual memory...')


            del global_imagery
            del global_pan    
            del global_fused
            del metadatas
            del temp_pan_meta
            gc.collect()

            print(f'')

            # %% DIVIDE GLOBAL

            print(f'scene area: {gdf_area}')
            print(f'target area: {target_area}')

            if gdf_area > target_area:
                print(f' dividing global imagery...')
                tiles:list[[tuple[ImageHWC, rasterio.Affine]]] = array_tools.divide(
                    image=global_fus_norm,
                    shape_file=data_frame,
                    transform=g_f_n_meta['transform'],
                    crs=g_f_n_meta['crs'],
                    tile_size=config.RESOLUTION,
                    overlap=128,
                    spatial_resolution=spatial_resolution
                    )
            else:
                tiles:list[ImageHWC] = [global_fus_norm]
        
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
                  
                fused_name: str = f'{source}_{processo.replace('/', '-')}_{str(csv_metadata['DATA'])}_{fusion}_{normalization}_{idx + 1}-{total_parts}.tiff'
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