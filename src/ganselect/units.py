"""明确单位转换；门控不引入数值容差或隐含裕量。"""

from decimal import Decimal

import pint

UNITS = pint.UnitRegistry(non_int_type=Decimal)
ALIASES = {"mOhm": "milliohm", "mΩ": "milliohm", "Ω": "ohm", "°C": "degC"}
PARAMETER_UNITS = {"vds": "volt", "vds_surge": "volt", "id": "ampere", "rds_on": "ohm",
                   "vgs": "volt", "vds_blocking": "volt", "voltage_class": "volt", "vds_breakdown": "volt",
                   "qg": "coulomb", "qoss": "coulomb", "tj": "degree_Celsius",
                   "rth_jc": "kelvin / watt", "rth_ja": "kelvin / watt"}


def convert(value: float | str | Decimal, unit: str, target: str) -> Decimal:
    try:
        number = Decimal(str(value))
        if not number.is_finite():
            raise ValueError("非有限数值")
        result = UNITS.Quantity(number, ALIASES.get(unit, unit)).to(target).magnitude
        return Decimal(str(result))
    except (pint.PintError, ArithmeticError, TypeError) as error:
        raise ValueError(f"单位转换无效：{unit} → {target}") from error


def temperature(value: float, unit: str, quantity_kind: str = "absolute") -> Decimal:
    if quantity_kind != "absolute" or "delta" in unit:
        raise ValueError("温升不能作为绝对结温")
    return convert(value, unit, "degree_Celsius")
