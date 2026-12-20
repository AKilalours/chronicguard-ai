25 patients made by Synthea 4.0.0 (https://github.com/synthetichealth/synthea, Apache License 2.0). None is a real person.
Taken from the 1,000-patient run of `src/warehouse/synthea.py`: the first 25 by ID with a small bundle. Bundles are cut down
to patients, encounters, claims, conditions and procedures. The made-up SSN, licence and passport numbers are left in on
purpose, so the tests can prove the loader drops them.
