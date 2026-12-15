# ICON aquaplanet case

Idealised aquaplanet (`nh_test_name = 'APE_nwp'`) with ICON's NWP physics, adapted from
ICON's own test experiment `run/exp.exclaim_ape_R02B04` (BSD-3-Clause, see the ICON
distribution), on a larger grid (R02B06, about 40 km) for scaling runs.

Input: only the grid, from the public ICON grid server: the grid file
`icon_grid_0024_R02B06_G.nc` (grid 24, R02B06, 327 680 cells, about 200 MB) and its
refinement information `icon_grid_0024_R02B06_G-grfinfo.nc` (about 27 MB), which ICON
reads with it. Download both into a directory of your choice and set `icon_grid_dir` in
`local.yaml` to that directory:

    mkdir -p /path/to/icon-grids && cd /path/to/icon-grids
    curl -O http://icon-downloads.mpimet.mpg.de/grids/public/edzw/icon_grid_0024_R02B06_G.nc
    curl -O http://icon-downloads.mpimet.mpg.de/grids/public/edzw/icon_grid_0024_R02B06_G-grfinfo.nc

The radiation data (`ecrad_data`) come with the ICON installation.

    jube run main.yaml -t sofia zen5_dense icon aquaplanet strong

Status: not yet run. The time step (180 s), job sizes and time-limit estimate are first
guesses.
