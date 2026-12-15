# aquaplanet: input files that ICON reads from its run directory. Sourced by icon.run.sh;
# $DATA = icon_data_dir, $ICON_ROOT = the ICON installation.
ICON_INPUT_FILES=(
    "icon_grid_0024_R02B06_G.nc $DATA/icon_grid_0024_R02B06_G.nc"
    "icon_grid_0024_R02B06_G-grfinfo.nc $DATA/icon_grid_0024_R02B06_G-grfinfo.nc"
    "ecrad_data                 $ICON_ROOT/externals/ecrad/data"
)
