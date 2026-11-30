"""Isolated M1 -> M2 prefill. No solver imports/calls and no implied approval.

The immutable full publication stays in M2 upstream_records; the frozen model
input only receives fields it actually accepts. Source height is never inferred
from ground elevation. M2 owns all scenario parameters and final validation.
"""
from __future__ import annotations
from typing import TYPE_CHECKING,Any
from .contracts import PublicationBundle
if TYPE_CHECKING:
    from modules.module2_scenario.scenario import Module2Scenario
from .repositories import M1Error
from .services import Module1Service

def apply_published_context(service: Module1Service,bundle: PublicationBundle | dict[str,Any] | str,scenario: Module2Scenario | dict[str,Any]) -> Module2Scenario:
    from modules.module2_scenario.scenario import Module2Scenario,STEADY,TRANSIENT,DEGADIS
    scenario=Module2Scenario.model_validate(scenario.model_dump(mode='python') if isinstance(scenario,Module2Scenario) else scenario)
    ctx=service.export_m2_context(bundle)
    if scenario.calculation_mode not in (STEADY,TRANSIENT,DEGADIS):
        raise M1Error('input_contract_error','calculation_mode','unsupported module 2 calculation mode')
    c=ctx.coordinate_system;g=ctx.gas_mixture;w=ctx.well_default
    coordinate={k:getattr(c,k) for k in ('coordinate_system_id','coordinate_system_name','origin_description','x_axis_direction','y_axis_direction','length_unit')}
    # Explicit interface representation conversion, not a coordinate transform.
    coordinate['epsg_code']=None if c.epsg_code is None else str(c.epsg_code)
    components=[x.model_dump(exclude={'property_source_id'}) for x in g.components]
    if scenario.calculation_mode==DEGADIS:
        # The DEGADIS project contract transports the normalized source-gas
        # composition as one pseudo-component.  Molar masses remain owned by
        # the single M1 property source rather than being duplicated here.
        components=[{k:item[k] for k in ('component_id','mole_fraction')} for item in components]
    data=dict(coordinate_system=coordinate,gas_mixture_id=g.gas_mixture_id,gas_mixture_version=g.version,
              components=components,source_x_m=w.x_m,source_y_m=w.y_m)
    if w.surface_category_default is not None:data['surface_category']=w.surface_category_default
    existing=scenario.model_parameters.values.get('source_data_versions',()) or ()
    versions=[dict(x) for x in existing if x['source_type'] not in ('coordinate_system','gas_mixture','project_record','well_record','source_record')]
    versions.extend(dict(source_type=r.kind,record_id=r.record_id,version=str(r.version)) for r in ctx.selected_record_versions)
    if scenario.calculation_mode==DEGADIS:
        # The immutable publication reference stored by M2 is the identity and
        # provenance for an ordinary heavy-gas scene.  These Gaussian-only
        # aliases are deliberately not inserted into the DEGADIS input model.
        data.pop('gas_mixture_id',None);data.pop('gas_mixture_version',None)
    else:
        data['source_data_versions']=versions
    # Remove stale derived assessment, so the frozen M2 builder recomputes it.
    # A null assessment is NOT equivalent to an absent derived field.
    from modules.module2_scenario.scenario import plain
    values=plain(scenario.model_parameters.values)
    values.update(data)
    if scenario.calculation_mode==TRANSIENT:values.pop('regime_assessment',None)
    return scenario.revise(model_parameters={'values':values},upstream_records=[{'source_type':'m1_publication','bundle':service.verify_bundle(bundle).model_dump(mode='json')}])
