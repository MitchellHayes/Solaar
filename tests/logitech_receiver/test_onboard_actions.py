import pytest
import yaml

from logitech_receiver import hidpp20
from logitech_receiver import onboard_actions as oa

# Profile 2 of a G502 X PLUS as G HUB wrote it (buttons then G-Shift buttons, 13 slots each)
G502X_PRIMARY = bytes.fromhex(
    "80010001 80010002 80010004 80010008 900b0000 80010010 90010000 90020000 900a0000 90030000 90040000 90100000 90110000"
)
G502X_GSHIFT = bytes.fromhex(
    "80010001 80010002 80020117 80010008 ffffffff 80010010 8002032b 8002012b 80020127 8002011d 8002011b 800300ea 800300e9"
)


@pytest.mark.parametrize("action", oa.ACTIONS, ids=lambda a: a.label)
def test_every_action_round_trips_and_describes_itself(action):
    button = oa.to_button(action.raw)
    assert oa.from_button(button) == action.raw
    assert oa.describe(action.raw) == action.label


@pytest.mark.parametrize("table", [G502X_PRIMARY, G502X_GSHIFT])
def test_g_hub_buttons_round_trip(table):
    for i in range(0, len(table), 4):
        raw = table[i : i + 4]
        assert oa.from_button(oa.to_button(raw)) == raw
        assert not oa.describe(raw).startswith("Unknown")


def test_describe_g_hub_keys():
    assert oa.describe(bytes.fromhex("80020117")) == "Ctrl+T"
    assert oa.describe(bytes.fromhex("8002032b")) == "Ctrl+Shift+Tab"
    assert oa.describe(bytes.fromhex("800300ea")) == "Volume down"
    assert oa.describe(oa.UNASSIGNED) == "Default"


def test_key_action():
    assert oa.key_action(0x01, 0x17) == bytes.fromhex("80020117")
    with pytest.raises(ValueError):
        oa.key_action(0x100, 0x17)
    names = dict(oa.key_names())
    assert names[0x17] == "T" and 0xE0 not in names


def test_raw_buttons_survive_profile_yaml():
    raw = oa.DISABLED
    button = oa.to_button(raw)
    loaded = yaml.safe_load(yaml.dump(button))
    assert isinstance(loaded, hidpp20.Button)
    assert oa.from_button(loaded) == raw


def test_profile_edit_changes_only_that_slot():
    data = bytearray(b"\xff" * 255)
    data[32 : 32 + len(G502X_PRIMARY)] = G502X_PRIMARY
    data[96 : 96 + len(G502X_GSHIFT)] = G502X_GSHIFT
    data[253:255] = hidpp20.common.crc16(bytes(data[:253])).to_bytes(2, "big")
    profile = hidpp20.OnboardProfile.from_bytes(1, 1, 11, 11, bytes(data))
    profile.gbuttons[2] = oa.to_button(oa.key_action(0x05, 0x06))  # Ctrl+Alt+C
    out = profile.to_bytes(255)
    changed = [i for i in range(253) if out[i] != data[i]]
    assert changed == [96 + 8 + 2, 96 + 8 + 3]


def test_layouts():
    class Dev:
        wpid = "4099"
        product_id = None

    layout = oa.layout_for(Dev())
    assert layout is oa.G502_X
    assert [s.index for s in layout.slots] == list(range(13))
    assert oa.layout_for(object()) is None
    assert len(oa.generic_layout(5).slots) == 5
