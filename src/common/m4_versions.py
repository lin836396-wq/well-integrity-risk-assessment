"""Registered model/schema pairs; legacy pairs remain valid."""
M4_SOURCE_PAIRS = {
    'jet_fire': frozenset((('m4_jet_fire_v1.0','m4_jet_fire_input_v1.0'),
                          ('m4_jet_fire_multicomponent_v1.1','m4_jet_fire_input_v1.1'))),
    'fireball': frozenset((('m4_fireball_v1.0','m4_fireball_input_v1.0'),
                          ('m4_fireball_v1.0','m4_fireball_input_v1.1'))),
    'vce': frozenset((('m4_vce_tno_v1.0','m4_vce_input_v1.0'),)),
}
