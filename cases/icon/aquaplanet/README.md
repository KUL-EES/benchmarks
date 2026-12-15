# ICON aquaplanet case

Idealised aquaplanet (`nh_test_name = 'APE_nwp'`) with ICON's NWP physics, adapted from
ICON's own test experiment `run/exp.exclaim_ape_R02B04` (BSD-3-Clause, see the ICON
distribution), on a larger grid (R02B06, about 40 km) for scaling runs.

Input: only the grid file `icon_grid_0024_R02B06_G.nc` (grid 24, R02B06), from the public
ICON grid server (http://icon-downloads.mpimet.mpg.de/grids/public/). Put it in a
directory and set `icon_data_dir` in `case.yaml` to that directory. The radiation data
(`ecrad_data`) come with the ICON installation.

    jube run main.yaml -t sofia zen5_dense icon aquaplanet strong

Status: not yet run. The time step (180 s), job sizes and time-limit estimate are first
guesses.
