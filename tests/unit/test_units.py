from decimal import Decimal
import pytest
from ganselect.units import convert, temperature


@pytest.mark.parametrize('value,unit,other,target', [(70,'mOhm',.07,'ohm'),(500,'kHz',500000,'Hz'),(5,'nC',5e-9,'C')])
def test_equivalence(value,unit,other,target):
    assert convert(value,unit,target) == Decimal(str(other))


def test_temperature():
    assert temperature(25,'degC') == temperature(298.15,'K') == 25
    with pytest.raises(ValueError):
        temperature(25,'K','rise')
    with pytest.raises(ValueError):
        temperature(25,'delta_degC')


@pytest.mark.parametrize('value,unit,target', [(650,'nC','V'),(1,'invented_unit','ohm'),('nan','V','V')])
def test_invalid(value,unit,target):
    with pytest.raises(ValueError):
        convert(value,unit,target)
