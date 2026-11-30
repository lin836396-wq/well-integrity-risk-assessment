"""Explicit synthetic vectors; not engineering coefficients or source frequencies."""
import pytest
from modules.module5_risk.contracts import *


def make_request(kind="jet_fire",values=(1000.0,2000.0),unit=None,basis=None):
    points=tuple(RiskPoint(point_id=f"P{i}",global_x_m=i*100,global_y_m=0,evaluation_height_m=1.5,target_category="test_target") for i in range(len(values)))
    grid=GridDefinition(grid_id="G",grid_version="v1",crs_definition="LOCAL: origin benchmark A; X east, Y north; z above flat ground",length_unit="m",support_type="point_set",points=points)
    source=SourceRecord(record_id="SRC",version="synthetic-v1",locator="Synthetic algebra tests only; no field data",sha256_value="a"*64,approval_status="approved",approval_record_id="test-only-approval")
    toxic=kind=="toxic_dispersion";blast=kind=="vce";pd=basis=="death_probability"
    quantity="death_probability" if pd else ("mass_concentration" if toxic else "overpressure" if blast else "heat_flux")
    unit=unit or ("1" if pd else "mg/m³" if toxic else "Pa" if blast else "W/m²")
    d=ConsequenceDataset(consequence_type=kind,result_dataset_id="D",producer_module="module3" if toxic else "module4",source_scenario_id="UP-S",source_run_id="UP-R",source_schema_version="m5_synthetic_publication_v1",model_version=f"synthetic_{kind}_v1",implementation_revision="test-v1",input_sha256="b"*64,artifact_sha256="c"*64,source_record_id="SRC",result_basis=basis or ("concentration" if toxic else "intensity"),result_layer="effect_result" if pd else "raw_numeric",time_mode="event_peak" if blast else "steady",species_id="H2S" if toxic else "not_applicable",quantity=quantity,unit=unit,physical_definition="positive_phase_peak_side_on_overpressure" if blast else "H2S_mass_concentration_at_receptor" if toxic else "incident_heat_flux_at_receptor",pressure_basis="gauge" if blast else None,pressure_phase="positive" if blast else None,pressure_statistic="peak" if blast else None,pressure_orientation="side_on" if blast else None,grid=grid,values=tuple(ConsequenceValue(point_id=f"P{i}",value=v,value_status="unknown" if v is None else "exact_zero" if v==0 else "valid",source_state="unknown" if v is None else "valid") for i,v in enumerate(values)),execution_status="succeeded",quality_status="SCREENING_ONLY",synthetic=True,source_warning_codes=(),effect_config_id="EFF" if pd else None,exposure_config_id="EXP" if pd else None)
    effect=EffectConfig(effect_config_id="EFF",version="synthetic-coefficients-v1",formula_id="upstream_pd" if pd else "probit_log_dose_v1",species_id=d.species_id if pd else "H2S",a=None if pd else 5,b=None if pd else 1,n=None if pd else 2,intensity_unit="1" if pd else "mg/m³",time_unit="not_applicable" if pd else "s",concentration_min=None if pd else 0,concentration_max=None if pd else 10000,duration_min_s=None if pd else 1,duration_max_s=None if pd else 3600,source_record_id="SRC",approval_status="approved",validity_record_id="synthetic-domain-only")
    exposure=ExposureConfig(exposure_config_id="EXP",version="test-v1",exposure_time_s=60 if toxic else 20,duration_source_id="SRC",approval_status="approved")
    s=RiskScenario(consequence_type=kind,physical_event_id="EVENT",scenario_id="S",model_variant_id="V",frequency_source_id="SRC",frequency_allocation_group="ALLOC",mutual_exclusion_group="MX",conditional_probability=1,annual_frequency=1e-4,release_frequency_a_inv=1e-4,probability_source_id="SRC",probability_definition="One exhaustive synthetic leaf; joint probability explicitly 1",factor_ids=("joint-leaf",),selected_for_risk=True,result_dataset_id="D",effect_config_id="EFF" if toxic or pd else None,exposure_config_id="EXP" if toxic or pd else None,population_state_id="DAY")
    pop=tuple(PopulationCell(population_cell_id=f"C{i}",population_membership_id=f"MEM{i}",population_version="test-pop-v1",population_state_id="DAY",population_count=33,source_record_id="SRC",spatial_mapping_record_id="synthetic-exact-point",allocations=(PopulationAllocation(risk_point_id=f"P{i}",weight=1),),exposure_group="unprotected",occupancy_basis="all_present") for i in range(len(values)))
    return RiskRequest(schema_version="m5_risk_exchange_v1.2",project_id="SYNTHETIC",calculation_run_id="RUN",scenario_set_version="test-v1",operator_id="pytest",risk_grid=grid,scenarios=(s,),datasets=(d,),sources=(source,),effects=(effect,) if toxic or pd else (),exposures=(exposure,) if toxic or pd else (),population=pop,criteria=None,mapping_method="identity",mapping_config_version="exact-v1",requested_scope=("ir","societal","judgement"))


@pytest.fixture
def make_case():return make_request


@pytest.fixture
def case():return make_request()
