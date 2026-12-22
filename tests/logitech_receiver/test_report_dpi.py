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


def test_extended_dpi_notification_reports_the_dpi_it_carries():
    from logitech_receiver import notifications
    from logitech_receiver.base import HIDPPNotification

    calls = []
    profiles = SimpleNamespace(profiles={1: SimpleNamespace(sector=1, resolutions=[800, 1200, 1600, 2400, 3200])})
    device = SimpleNamespace(
        features=_Features({12: SupportedFeature.ONBOARD_PROFILES, 7: SupportedFeature.EXTENDED_ADJUSTABLE_DPI}),
        settings=[SimpleNamespace(name="dpi_extended", _value={0: 1200, 1: 1200})],
        setting_callback=lambda dev, cls, values: calls.append((cls.name, values)),
        profiles=profiles,  # stale: the mouse now has 600/800/1200
        feature_request=lambda *a: b"\x00\x01",
        present=True,
    )
    # what the mouse sends when sniper drops to 600: DPI index 0, then the DPI itself
    index = HIDPPNotification(0x11, 1, 12, 0x10, bytes([0]) + bytes(15))
    dpi = HIDPPNotification(0x11, 1, 7, 0x00, bytes.fromhex("0002580258") + bytes(11))
    notifications._process_feature_notification(device, index)
    assert calls == []  # the index is ignored: the stale copy would say 800
    notifications._process_feature_notification(device, dpi)
    assert ("dpi_extended", [{0: 600, 1: 600}]) in calls


class _Features(dict):
    """index -> feature, answering `feature in features` like a device's feature list."""

    def get_feature(self, index):
        return self[index]

    def __contains__(self, feature):
        return feature in self.values()
