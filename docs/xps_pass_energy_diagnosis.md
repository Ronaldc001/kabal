# XPS pass-energy diagnosis (2026-11-22)

Every file of `tests/data/xps` imported into a scratch project as the app's import does (batch / name from the position name or file name, grouping on), BEFORE the lowest-PE default: per sample entry every region line, every file holding it, its pass energy and step, the copy used by default and why. Produced by a read-only scratch script in this session.

| Sample entry | Region | File | Kind | Region # | PE (eV) | Step (eV) | Copy used | Why | Flag |
|---|---|---|---|---|---|---|---|---|---|
| B21_prist_01 (XPS-0004) | Survey | Ronal_01_155_3_B21_prist_01.spe | spectrum | 1 | 224 | 0.8 | **default** | only copy |  |
| B21_prist_01 (XPS-0004) | Li 1s | Ronal_01_155_3_B21_prist_01.spe | spectrum | 2 | 27 | 0.1 | **default** | only copy |  |
| B21_prist_01 (XPS-0004) | P 2p | Ronal_01_155_3_B21_prist_01.spe | spectrum | 3 | 27 | 0.1 | **default** | only copy |  |
| B21_prist_01 (XPS-0004) | S 2p | Ronal_01_155_3_B21_prist_01.spe | spectrum | 4 | 27 | 0.1 | **default** | only copy |  |
| B21_prist_01 (XPS-0004) | Cl 2p | Ronal_01_155_3_B21_prist_01.spe | spectrum | 5 | 27 | 0.1 | **default** | only copy |  |
| B21_prist_01 (XPS-0004) | C 1s | Ronal_01_155_3_B21_prist_01.spe | spectrum | 6 | 27 | 0.1 | **default** | only copy |  |
| B21_prist_01 (XPS-0004) | O 1s | Ronal_01_155_3_B21_prist_01.spe | spectrum | 7 | 27 | 0.1 | **default** | only copy |  |
| B21_05V_Dch_02 (XPS-0006) | Survey | Ronal_01_163_17_B21_05V_Dch_02_1.pro | profile | 1 | 224 | 0.8 | **default** | only copy |  |
| B21_05V_Dch_02 (XPS-0006) | C 1s | Ronal_01_163_17_B21_05V_Dch_02_1.pro | profile | 2 | 55 | 0.1 | **default** | only copy |  |
| B21_05V_Dch_02 (XPS-0006) | O 1s | Ronal_01_163_17_B21_05V_Dch_02_1.pro | profile | 3 | 55 | 0.1 | **default** | only copy |  |
| B21_05V_Dch_02 (XPS-0006) | S 2p | Ronal_01_163_17_B21_05V_Dch_02_1.pro | profile | 4 | 55 | 0.1 | **default** | only copy |  |
| B21_05V_Dch_02 (XPS-0006) | Cl 2p | Ronal_01_163_17_B21_05V_Dch_02_1.pro | profile | 5 | 55 | 0.1 | **default** | only copy |  |
| B21_05V_Dch_02 (XPS-0006) | P 2p | Ronal_01_163_17_B21_05V_Dch_02_1.pro | profile | 6 | 55 | 0.1 | **default** | only copy |  |
| B21_21V_Ch_01 (XPS-0005) | Survey | Ronal_01_162_16_B21_21V_Ch_01.spe | spectrum | 1 | 224 | 0.8 | **default** | only copy |  |
| B21_21V_Ch_01 (XPS-0005) | Li 1s | Ronal_01_162_16_B21_21V_Ch_01.spe | spectrum | 2 | 27 | 0.1 | **default** | only copy |  |
| B21_21V_Ch_01 (XPS-0005) | P 2p | Ronal_01_162_16_B21_21V_Ch_01.spe | spectrum | 3 | 27 | 0.1 | **default** | only copy |  |
| B21_21V_Ch_01 (XPS-0005) | S 2p | Ronal_01_162_16_B21_21V_Ch_01.spe | spectrum | 4 | 27 | 0.1 | **default** | only copy |  |
| B21_21V_Ch_01 (XPS-0005) | Cl 2p | Ronal_01_162_16_B21_21V_Ch_01.spe | spectrum | 5 | 27 | 0.1 | **default** | only copy |  |
| B21_21V_Ch_01 (XPS-0005) | C 1s | Ronal_01_162_16_B21_21V_Ch_01.spe | spectrum | 6 | 27 | 0.1 | **default** | only copy |  |
| B21_21V_Ch_01 (XPS-0005) | O 1s | Ronal_01_162_16_B21_21V_Ch_01.spe | spectrum | 7 | 27 | 0.1 | **default** | only copy |  |
| B21_-013V_Dch_03 (XPS-0008) | Survey | Ronal_01_172_19_B21_-013V_Dch_03.spe | spectrum | 1 | 224 | 0.8 | **default** | only copy |  |
| B21_-013V_Dch_03 (XPS-0008) | C 1s | Ronal_01_172_19_B21_-013V_Dch_03.spe | spectrum | 2 | 27 | 0.1 | **default** | only copy |  |
| B25_035V_Dch_01 (XPS-0001) | Survey | Ronal_01_120_14_B25_035V_Dch_01.spe | spectrum | 1 | 224 | 0.8 | **default** | first copy in file order (first file imported, then region index); no PE rule |  |
| B25_035V_Dch_01 (XPS-0001) | Survey | Ronal_01_151_14_B25_035V_Dch_01.spe | spectrum | 1 | 224 | 0.8 |  |  |  |
| B25_035V_Dch_01 (XPS-0001) | C 1s | Ronal_01_120_14_B25_035V_Dch_01.spe | spectrum | 2 | 55 | 0.1 | **default** | first copy in file order (first file imported, then region index); no PE rule | **MIXED PE: 27 / 55 eV** |
| B25_035V_Dch_01 (XPS-0001) | C 1s | Ronal_01_151_14_B25_035V_Dch_01.spe | spectrum | 6 | 27 | 0.1 |  |  | **MIXED PE: 27 / 55 eV** |
| B25_035V_Dch_01 (XPS-0001) | Li 1s | Ronal_01_151_14_B25_035V_Dch_01.spe | spectrum | 2 | 27 | 0.1 | **default** | only copy |  |
| B25_035V_Dch_01 (XPS-0001) | P 2p | Ronal_01_151_14_B25_035V_Dch_01.spe | spectrum | 3 | 27 | 0.1 | **default** | only copy |  |
| B25_035V_Dch_01 (XPS-0001) | S 2p | Ronal_01_151_14_B25_035V_Dch_01.spe | spectrum | 4 | 27 | 0.1 | **default** | only copy |  |
| B25_035V_Dch_01 (XPS-0001) | Cl 2p | Ronal_01_151_14_B25_035V_Dch_01.spe | spectrum | 5 | 27 | 0.1 | **default** | only copy |  |
| B25_035V_Dch_01 (XPS-0001) | Ti 2p | Ronal_01_151_14_B25_035V_Dch_01.spe | spectrum | 7 | 27 | 0.1 | **default** | only copy |  |
| B25_035V_Dch_01 (XPS-0001) | O 1s | Ronal_01_151_14_B25_035V_Dch_01.spe | spectrum | 8 | 27 | 0.1 | **default** | only copy |  |
| B25_prist_01 (XPS-0002) | Survey | Ronal_01_149_12_B25_prist_01.spe | spectrum | 1 | 224 | 0.8 | **default** | only copy |  |
| B25_prist_01 (XPS-0002) | Li 1s | Ronal_01_149_12_B25_prist_01.spe | spectrum | 2 | 27 | 0.1 | **default** | only copy |  |
| B25_prist_01 (XPS-0002) | P 2p | Ronal_01_149_12_B25_prist_01.spe | spectrum | 3 | 27 | 0.1 | **default** | only copy |  |
| B25_prist_01 (XPS-0002) | S 2p | Ronal_01_149_12_B25_prist_01.spe | spectrum | 4 | 27 | 0.1 | **default** | only copy |  |
| B25_prist_01 (XPS-0002) | Cl 2p | Ronal_01_149_12_B25_prist_01.spe | spectrum | 5 | 27 | 0.1 | **default** | only copy |  |
| B25_prist_01 (XPS-0002) | C 1s | Ronal_01_149_12_B25_prist_01.spe | spectrum | 6 | 27 | 0.1 | **default** | only copy |  |
| B25_prist_01 (XPS-0002) | Ti 2p | Ronal_01_149_12_B25_prist_01.spe | spectrum | 7 | 27 | 0.1 | **default** | only copy |  |
| B25_prist_01 (XPS-0002) | O 1s | Ronal_01_149_12_B25_prist_01.spe | spectrum | 8 | 27 | 0.1 | **default** | only copy |  |
| B25_05V_Dch_01 (XPS-0007) | Survey | Ronal_01_164_13_B25_05V_Dch_01_1.pro | profile | 1 | 224 | 0.8 | **default** | only copy |  |
| B25_05V_Dch_01 (XPS-0007) | Ti 2p | Ronal_01_164_13_B25_05V_Dch_01_1.pro | profile | 2 | 55 | 0.1 | **default** | first copy in file order (first file imported, then region index); no PE rule |  |
| B25_05V_Dch_01 (XPS-0007) | Ti 2p | Ronal_01_164_13_B25_05V_Dch_01_1.pro | profile | 4 | 55 | 0.1 |  |  |  |
| B25_05V_Dch_01 (XPS-0007) | Ti 2p | Ronal_01_164_13_B25_05V_Dch_01_1.pro | profile | 6 | 55 | 0.1 |  |  |  |
| B25_05V_Dch_01 (XPS-0007) | C 1s | Ronal_01_164_13_B25_05V_Dch_01_1.pro | profile | 3 | 55 | 0.1 | **default** | only copy |  |
| B25_05V_Dch_01 (XPS-0007) | Cl 2p | Ronal_01_164_13_B25_05V_Dch_01_1.pro | profile | 5 | 55 | 0.1 | **default** | only copy |  |

Not imported: ronal_01_101.vms (not a PHI .spe / .pro file: not imported)

Only one group holds a region at more than one pass energy: **B25_035V_Dch_01, C 1s at 55 eV (file 120) and 27 eV (file 151)**; the old default used the PE 55 copy because file 120 was imported first. Since 2026-11-22 the default is the PE 27 copy (lowest PE) unless the user chooses another in This region.
