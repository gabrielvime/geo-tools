#import stac, shape_tools, config, web_tiles
import argparse
import cbers_example as cbers_imagery
import sentinel2_example as sentinel_imagery
import rasterio
import numpy as np

def main(source, test=False):

    if test:
        print(f'\n TEST MODE \n')
        ##################################################################################

        with rasterio.open("PA/CBERS/POSITIVE/850044-2014/cbers_850044-2014_2026-06-15_gram-schmidt_w-min-max_1-1.tiff") as source:
            rgb_nir_imagery = source.read([1,2,3,5])

        npz_file = np.load("normalization_bounds.npz")
        p1 = npz_file["p1"]
        p99 = npz_file["p99"]
        print("Limites carregados (p1):", p1)
        print("Limites carregados (p99):", p99)
        print("Min/Max brutos da cena:", np.nanmin(rgb_nir_imagery, axis=(0, 1)), np.nanmax(rgb_nir_imagery, axis=(0, 1)))
        
            
        ##############################################################################
        exit()


    #### BUILDING MINING DATASET FOR CBERS, SENTINEL AND LANDSAT ####

    # FUSIONS
    #   'gsa':
    #   'gram-schmidt'
    if source == 'cbers':
        cbers_imagery.main(fusion='gram-schmidt', normalization='rs_10bit')
    elif source == 'sentinel-2':
        sentinel_imagery.main(source=source)

    # list shapes
    


        
        

if __name__ == "__main__":
    
    parser = argparse.ArgumentParser(description='get sattellite imagery from desired source')

    parser.add_argument('--source', type=str, required=True, help='cbers, google, sentinel-2...')
    parser.add_argument('--test', type=bool, required=False, help='test mode')

    args = parser.parse_args()

    main(source=args.source, test=args.test)

    