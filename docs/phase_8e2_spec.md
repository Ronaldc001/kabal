# Phase 8e.2: Read metadata from .mpr

Read active mass, characteristic mass, electrode area and battery capacity from the EC-Lab
.mpr VMP settings module.

1. Validation (no "twin field" equality check — the two masses are independent user fields):
   - module shortname and version guard;
   - structural check: known text fields in the same module (e.g. the length-prefixed comments
     string you located) decode at their expected positions, proving alignment;
   - plausibility ranges (mass 0.01–5000 mg, area 0.01–100 cm², capacity 0.0001–10000 mAh;
     reject NaN/inf/<=0);
   - cross-check against the .mpt header when a twin .mpt exists.
   Any failure: leave field empty, log the reason, never guess.
   Rule 15: give a source for "version 0 is common to EC-Lab v10.x/v11.x" or remove the claim.

2. Mass (user decision): the user usually enters the CAM mass in both EC-Lab fields but is
   not certain.
   - Use "Mass of active material" as active mass (AMBER, from file).
   - Store "Characteristic mass" separately.
   - If both exist and differ by more than 0.1 %, show an AMBER warning on the mass field:
     "File masses differ: active X mg vs characteristic Y mg" with a one-click choice.
     Never pick silently. If they match, no warning.

3. "Battery capacity" is the theoretical capacity entered by the user -> theoretical_capacity
   (AMBER, from file, unconfirmed).

4. Never parse the comments block for values (it contains "COMPOSITE MASS 5,76mg", which must
   not be used). Never overwrite user-edited metadata.

5. Tests: iterate over every .mpr in tests/data/mpr_settings/ (new folder; the user will add
   .mpr + .mpt pairs from other cells) that has a twin .mpt; assert extracted values match the
   .mpt header or extraction refused cleanly. Also keep the XCL08 checks. Never modify existing
   tests/data files.

6. Related tests during development, full suite once at the end. Do not commit; stop for review.
