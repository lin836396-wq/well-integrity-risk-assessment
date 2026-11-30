"""Composition-only defaults for new drafts; never changes a saved scene or runs a model."""
from PySide6.QtWidgets import QLabel
from .scenario_workspace import DEGADIS, STEADY, dumps, loads, plain
from .model_advice import composition_advice, composition_mass_text, AIR_MOLAR_MASS_G_MOL
from .model_advice_panel import transferred_parameters


class CompositionSelectionMixin:
    def __init__(self, host):
        self._composition_busy = False
        self._composition_drafts = {}
        self._composition_extra_inputs = {}
        self._composition_origin_mode = None
        self._composition_explicit_mode = False
        super().__init__(host)
        self.composition_hint = QLabel()
        self.composition_hint.setWordWrap(True)
        self.layout().insertWidget(4, self.composition_hint)
        self.mode.activated.connect(self._explicit_composition_choice)
        self._composition_hint()

    def _selection(self):
        return (loads(self.doc.composition_selection_json) or {}) if self.doc else {}

    def _source_record(self, source_type):
        selected = self._selection().get('region')
        if (source_type == 'm1_region_selection' and selected and self.doc
                and self.doc.scenario.scenario_id not in self.saved_docs):
            return selected
        original = super()._source_record(source_type)
        if original is None and source_type == 'm1_region_selection':
            return self._selection().get('region')
        return original

    def _populate_source_controls(self):
        super()._populate_source_controls()
        region = self._selection().get('region')
        if region and region.get('station_id') is None:
            self.station_combo.setCurrentIndex(0)
            self._populate_gas_choices(self._regions.get(self.region_combo.currentData()), None)

    def _composition_context(self):
        if not self.doc or not hasattr(self, 'region_combo'):
            return None, None, None
        region = self._regions.get(self.region_combo.currentData())
        station = self.station_combo.currentData()
        if region is None or not station:
            return region, station, None
        resolution = self.source_catalog.current_gas(region, station)
        if resolution.record is None:
            return region, station, None
        return region, station, composition_advice(resolution.record)

    def _composition_hint(self):
        if not hasattr(self, 'composition_hint'):
            return
        try:
            region, station, result = self._composition_context()
        except (ValueError, KeyError, TypeError) as error:
            self.composition_hint.setText('按组分无法判断：' + str(error))
            return
        text = ''
        if result and result['heavy']:
            auto = self._selection().get('selection') == 'composition'
            text = ('该气体按重气处理，已自动选择重气扩散。' if auto else '该气体按重气处理；当前模型保持用户选择。')
            text += (f' 井站：{self.station_combo.currentText()}；平均摩尔质量 '
                     f'{composition_mass_text(result["molar_mass_g_mol"])} g/mol（空气参考值 '
                     f'{AIR_MOLAR_MASS_G_MOL:g} g/mol）。')
        self.composition_hint.setText(text)
        self.composition_hint.setVisible(bool(text))

    def render(self):
        super().render()
        self._composition_hint()  # Read only: rendering never makes a revision/default.
        if self.doc and self.active_mode == DEGADIS and self.view_state == 'view':
            values = plain(self.doc.scenario.model_parameters.values)
            wind = self.editors.get('wind_speed_at_reference_height_m_s', (None,))[0]
            inherited = any(r.get('source_type') == 'm1_weather_record'
                            for r in self.doc.scenario.upstream_records)
            height = values.get('wind_reference_height_m')
            if inherited and wind is not None and height is not None:
                form = self._form_for(wind)
                if form and form.labelForField(wind):
                    form.labelForField(wind).setText(f'继承区域风速（参考高度 {height:g} m）[m/s]')

    def reset(self):
        if self._selection().get('selection') == 'composition':
            self.select_mode(self._composition_origin_mode or STEADY)
        self._composition_drafts.clear()
        self._composition_extra_inputs.clear()
        self._composition_origin_mode = None
        self._composition_explicit_mode = False
        super().reset()

    def new(self):
        region_key = self.region_combo.currentData() if hasattr(self, 'region_combo') else None
        station_id = self.station_combo.currentData() if hasattr(self, 'station_combo') else None
        gas_page = getattr(getattr(self.host, 'm1_data', None), 'gas_page', None)
        if region_key is None and gas_page is not None and gas_page.current is not None:
            record = gas_page.current
            region_key = (record.region_record_id, record.region_version)
            if len(record.station_ids) == 1:
                station_id = record.station_ids[0]
        if region_key is None and gas_page is not None and gas_page._context:
            # Navigation reloads the composition form, clearing `current` while
            # its active project/region association remains valid.
            workspace_id, region_id, region_version = gas_page._context
            if workspace_id == self.host.session.document.workspace_id:
                region_key = (region_id, region_version)
        before = self.doc
        prior_values = plain(before.scenario.model_parameters.values) if before else {}
        super().new()
        if self.doc is not before:
            self._composition_drafts = {}
            self._composition_extra_inputs = {}
            self._composition_origin_mode = self.active_mode
            if self._composition_explicit_mode:
                region, station, _ = self._composition_context()
                self._remember_selection(region, station, 'manual')
            self._composition_explicit_mode = False
            # A new scene created from the currently associated scene may reuse
            # its source facts, without changing the saved scene or its model.
            for key in ('release_rate_kg_s','release_area_m2','release_diameter_m','gas_temperature_k',
                        'mass_release_rate_kg_s','equivalent_source_radius_m','source_temperature_k',
                        'surface_roughness_length_m','release_duration_s','grid_dx_m','grid_dy_m'):
                if key in prior_values:
                    self._set_parameter(key, prior_values[key])
            if region_key is not None:
                index = self._find_combo_data(self.region_combo, region_key)
                if index >= 0:
                    self.region_combo.setCurrentIndex(index)
                    if station_id and self.station_combo.findData(station_id) >= 0:
                        self.station_combo.setCurrentIndex(self.station_combo.findData(station_id))
            self._recommend_composition()

    def _explicit_composition_choice(self, *_):
        if self.doc is None:
            self._composition_explicit_mode = True
        elif self.doc.scenario.scenario_id not in self.saved_docs:
            region, station, _ = self._composition_context()
            self._remember_selection(region, station, 'manual')
            self._composition_hint()

    def _update_source_enabled(self):
        super()._update_source_enabled()
        # Association only; automatic model selection does not save a revision.
        if self.doc and self.active_mode == DEGADIS:
            writable = self.view_state in ('new', 'edit') and not self.host.session.readonly
            self.region_combo.setEnabled(writable)
            self.station_combo.setEnabled(writable)

    def _refresh_assignment(self):
        super()._refresh_assignment()
        if self.doc and self.active_mode == DEGADIS and hasattr(self, 'region_combo'):
            region = self._regions.get(self.region_combo.currentData())
            if region is not None and self.station_combo.currentData():
                self.assignment_label.setText(f'所属区域：{region.name}　｜　所属井站：{self.station_combo.currentText()}')

    def _source_changed(self, *args):
        super()._source_changed(*args)
        if not self._source_loading:
            self._recommend_composition()
            self._sync_heavy_sources()

    def _sync_source_controls(self):
        if self.doc and self.active_mode == DEGADIS:
            self._pending_source_records = {r['source_type']: plain(r)
                for r in self.doc.scenario.upstream_records
                if r['source_type'] in ('m1_region_selection','m1_gas_composition','m1_weather_record')}
            self._sync_heavy_sources()
            return
        super()._sync_source_controls()

    def _sync_heavy_sources(self):
        """Adopt the selected region's saved data into an editable heavy draft.

        Saved/view-only documents retain their exact historical input. Missing
        source terms remain editable; no temperature/radius/rate is invented.
        """
        if (not self.doc or self.active_mode != DEGADIS or self.loading or
                self.view_state not in ('new', 'edit')):
            return
        region = self._regions.get(self.region_combo.currentData())
        station_id = self.station_combo.currentData()
        if region is None or not station_id:
            return
        from .scenario_sources import gas_components
        station = next((s for s in region.stations if s.station_id == station_id), None)
        if station is None:
            return
        values = dict(plain(self.doc.scenario.model_parameters.values))
        # Preserve all typed source fields before adopting read-only base data.
        for key, (editor, definition) in self.editors.items():
            value = self._editor_model_value(key, editor, definition)
            if value is not None:
                values[key] = value
            else:
                values.pop(key, None)
        values.update(coordinate_system=region.coordinate_system,
                      source_x_m=station.x_m, source_y_m=station.y_m,
                      domain_x_min_m=region.x_min_m, domain_x_max_m=region.x_max_m,
                      domain_y_min_m=region.y_min_m, domain_y_max_m=region.y_max_m)
        records = {'m1_region_selection': dict(source_type='m1_region_selection',
            record_id=region.aggregate_id, version=str(region.version), station_id=station_id,
            station_name=station.name, map_bounds_m=[region.x_min_m,region.x_max_m,region.y_min_m,region.y_max_m],
            station_xy_m=[station.x_m,station.y_m], source_sha256=region.content_sha256)}
        resolution = self.source_catalog.current_gas(region, station_id)
        if resolution.record is not None:
            gas = resolution.record
            values['components'] = [{k:v for k,v in row.items() if k in ('component_id','mole_fraction')}
                                    for row in gas_components(gas)]
            records['m1_gas_composition'] = dict(source_type='m1_gas_composition',
                record_id=gas.composition_id, version=str(gas.version), source_sha256=gas.content_sha256)
        selected = self._selected_weather_values()
        if selected is not None:
            weather, mode, index, condition, weather_values = selected
            values.update(weather_values)
            values['wind_speed_at_reference_height_m_s'] = condition.representative_speed_m_s
            values['ambient_pressure_pa_a'] = weather_values['ambient_pressure_pa']
            self._set_adopted_wind(condition.direction_deg, condition.representative_speed_m_s)
            records['m1_weather_record'] = dict(source_type='m1_weather_record',
                record_id=weather.weather_id, version=str(weather.version), condition_mode=mode,
                condition_index=index, source_sha256=weather.content_sha256,
                wind_from_deg=condition.direction_deg, representative_speed_m_s=condition.representative_speed_m_s)
            wind = self.editors.get('wind_speed_at_reference_height_m_s', (None,))[0]
            if wind is not None:
                wind.setReadOnly(True)
                form = self._form_for(wind)
                if form and form.labelForField(wind):
                    form.labelForField(wind).setText(f'继承区域风速（参考高度 {weather.measurement_height_m:g} m）[m/s]')
        values = transferred_parameters(values, DEGADIS, DEGADIS)
        for key, value in values.items():
            self._set_parameter(key, value)
        self._pending_source_records = records

    def _remember_selection(self, region, station, selection):
        record = dict(selection=selection, region=None)
        if region is not None:
            record['region'] = dict(source_type='m1_region_selection',
                record_id=region.aggregate_id, version=region.version, station_id=station)
        self.doc = self.doc.model_copy(update={'composition_selection_json': dumps(record)})
        self.drafts[self.active_mode] = self.doc

    def _recommend_composition(self):
        if self._composition_busy or self.loading or not self.doc:
            return
        region, station, result = self._composition_context()
        saved = self.doc.scenario.scenario_id in self.saved_docs or self.view_state == 'view'
        selection = self._selection().get('selection')
        if saved:
            self._composition_hint()
            return
        if selection == 'manual':
            self._remember_selection(region, station, selection)
            self._composition_hint()
            return
        self._composition_busy = True
        try:
            if result and result['heavy']:
                self._remember_selection(region, station, 'composition')
                if self.active_mode != DEGADIS:
                    self._change_composition_model(DEGADIS, region, station, 'composition')
            elif selection == 'composition':
                # A previous automatic choice must not follow another station.
                target = self._composition_origin_mode
                if target and target != self.active_mode:
                    self._change_composition_model(target, region, station, 'default')
                else:
                    self._remember_selection(region, station, 'default')
            self._composition_hint()
        finally:
            self._composition_busy = False

    def _capture_model_draft(self):
        # Capture typed draft inputs without requiring unrelated missing source
        # data. Invalid text aborts the switch; no parameter is silently dropped.
        values = {}
        for key, (editor, definition) in self.editors.items():
            value = self._editor_model_value(key, editor, definition)
            if value is not None:
                values[key] = value
        self.doc = self.api.edit(self.doc, parameters=values, name=self.name.text(),
                                 description=self.description.text())
        self._composition_extra_inputs[self.active_mode] = {
            group: {key: edit.text() for key, edit in getattr(self, group, {}).items()}
            for group in ('dynamic_time_edits', 'series_edits', 'budget_edits')}
        self._composition_drafts[self.active_mode] = self.doc
        self.drafts[self.active_mode] = self.doc

    def _change_composition_model(self, target, region, station, selection):
        self._capture_model_draft()
        old = self.doc
        destination = self._composition_drafts.get(target)
        if destination is None:
            values = transferred_parameters(plain(old.scenario.model_parameters.values), self.active_mode, target)
            destination = self.api.edit(
                self.api.new(target, old.scenario.scenario_name or ''),
                parameters=values,
                upstream_records=plain(old.scenario.upstream_records),
            )
            if old.publication is not None:
                destination = destination.model_copy(update={'publication': old.publication})
        self.doc = destination
        self.select_mode(target)
        self._remember_selection(region, station, selection)
        self.dirty = True
        self.view_state = 'new'
        self.render()
        self._sync_heavy_sources()
        for group, fields in self._composition_extra_inputs.get(target, {}).items():
            for key, text in fields.items():
                if key in getattr(self, group, {}):
                    getattr(self, group)[key].setText(text)

    def switch(self):
        if self.loading:
            return
        target = self.mode.currentData()
        new_draft = self.doc is not None and self.doc.scenario.scenario_id not in self.saved_docs
        first_heavy_draft = target == DEGADIS and target not in self.drafts
        if new_draft and (first_heavy_draft or self._selection().get('selection') in ('composition', 'manual', 'default')):
            self.select_mode(self.active_mode)
            region, station, _ = self._composition_context()
            self._change_composition_model(target, region, station, 'manual')
        else:
            super().switch()
            if self.doc and self.active_mode == target and self.doc.scenario.scenario_id not in self.saved_docs:
                region, station, _ = self._composition_context()
                self._remember_selection(region, station, 'manual')
        self._composition_hint()
