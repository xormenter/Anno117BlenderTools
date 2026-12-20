# bridge/incidents

Incident dummies and the incident effect preview in the scene.

- `incident_dummies.py`: the ifo `Dummy` boxes of an asset as `core.incidents.DummyInfo` (asset space, Anno axes), the build-blocker footprint, and the next free `<Prefix>_<n>` name.
- `incident_preview.py`: builds the preview collection `Incident Preview (<root>)`: one Empty per planned `Spawn`, instancing the cfg from the library (a sphere placeholder until the library has it), held on its dummy by a Child Of constraint without scale, so moving a dummy moves its effects. Preview objects are not parented to the asset and have no `anno.kind`, so they are never exported.
- `incident_driver.py`: deferred rebuilds (timer) for the property update callbacks, and the rebuild after a library build.
