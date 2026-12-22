from types import SimpleNamespace

from logitech_receiver import settings_templates
from logitech_receiver.hidpp20_constants import SupportedFeature


def _device(features, settings=()):
    calls = []
    device = SimpleNamespace(
        features=features,
        settings=list(settings),
        setting_callback=lambda dev, cls, values: calls.append((cls.name, values)),
    )
    return device, calls


def test_report_dpi_reaches_extended_dpi_setting_with_y():
    setting = SimpleNamespace(name="dpi_extended", _value={0: 1200, 1: 1200})
    device, calls = _device([SupportedFeature.EXTENDED_ADJUSTABLE_DPI], [setting])
    settings_templates.report_dpi(device, 1600)
    assert ("dpi", [1600]) in calls
    assert ("dpi_extended", [{0: 1600, 1: 1600}]) in calls


def test_report_dpi_x_only_and_plain_dpi():
    setting = SimpleNamespace(name="dpi_extended", _value={0: 800})
    device, calls = _device([SupportedFeature.EXTENDED_ADJUSTABLE_DPI], [setting])
    settings_templates.report_dpi(device, 800)
    assert [c for c in calls if c[0] == "dpi_extended"] == [("dpi_extended", [{0: 800}])]

    device, calls = _device([SupportedFeature.ADJUSTABLE_DPI])
    settings_templates.report_dpi(device, 800)
    assert calls == [("dpi", [800])]


def test_report_dpi_without_callback():
    device = SimpleNamespace(features=[], settings=[], setting_callback=None)
    settings_templates.report_dpi(device, 800)  # nothing to do, no error


def test_reported_value_can_be_applied_to_the_real_setting():
    # the UI applies a one-item report with setting.update(), which every setting has
    assert len(_reported(1600)) == 1
    assert hasattr(settings_templates.ExtendedAdjustableDpi, "update")


def _reported(dpi):
    setting = SimpleNamespace(name="dpi_extended", _value={0: 1200, 1: 1200})
    device, calls = _device([SupportedFeature.EXTENDED_ADJUSTABLE_DPI], [setting])
    settings_templates.report_dpi(device, dpi)
    return [values for name, values in calls if name == "dpi_extended"][0]
