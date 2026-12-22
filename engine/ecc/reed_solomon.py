"""Reed-Solomon error correction, written from scratch.

Data bytes are treated as the coefficients of a polynomial. Parity bytes are added so that the
whole codeword is divisible by a known generator polynomial. Damage breaks that property, and how
it breaks reveals where the wrong bytes are and what they should be. With n parity bytes, any
n // 2 wrong bytes can be repaired, wherever they are.

The arithmetic happens in GF(256), where every byte except 0 has an inverse and nothing overflows:
adding is XOR, and multiplying adds logarithms. Polynomials are lists, lowest power first.
"""

from functools import cache

MAX_CODEWORD = 255

_FIELD_POLYNOMIAL = 0x11D


class UncorrectableError(Exception):
    """More bytes are wrong than the parity can repair."""


def _power_tables() -> tuple[list[int], list[int]]:
    powers, logs = [0] * 510, [0] * 256
    value = 1
    for exponent in range(255):
        # The second copy lets _multiply add two logarithms without a modulo.
        powers[exponent] = powers[exponent + 255] = value
        logs[value] = exponent
        value <<= 1
        if value > 255:
            value ^= _FIELD_POLYNOMIAL
    return powers, logs


_POWERS, _LOGS = _power_tables()


def _multiply(a: int, b: int) -> int:
    return _POWERS[_LOGS[a] + _LOGS[b]] if a and b else 0


def _divide(a: int, b: int) -> int:
    return _POWERS[_LOGS[a] - _LOGS[b] + 255] if a else 0


def _evaluate(polynomial: list[int], x: int) -> int:
    result = 0
    for coefficient in reversed(polynomial):
        result = _multiply(result, x) ^ coefficient
    return result


@cache
def _generator(parity: int) -> tuple[int, ...]:
    """Return the logarithms of the generator's coefficients, highest power (always 1) left out."""
    polynomial = [1]
    for exponent in range(parity):
        root = _POWERS[exponent]
        shifted = [0, *polynomial]
        scaled = [*(_multiply(root, coefficient) for coefficient in polynomial), 0]
        polynomial = [a ^ b for a, b in zip(shifted, scaled, strict=True)]
    return tuple(_LOGS[coefficient] for coefficient in polynomial[-2::-1])


def parity_bytes(data: bytes, parity: int) -> bytes:
    """Return the parity to append to the data: the remainder of dividing by the generator."""
    generator = _generator(parity)
    remainder = [0] * parity
    for byte in data:
        factor = byte ^ remainder[0]
        remainder = [*remainder[1:], 0]
        if factor:
            log = _LOGS[factor]
            remainder = [r ^ _POWERS[log + g] for r, g in zip(remainder, generator, strict=True)]
    return bytes(remainder)


def correct(codeword: bytes, parity: int) -> bytes:
    """Repair a codeword and return its data, or raise UncorrectableError."""
    received = list(reversed(codeword))
    syndromes = _syndromes(received, parity)
    if any(syndromes):
        locator = _error_locator(syndromes)
        for power in _error_powers(locator, len(received)):
            received[power] ^= _error_value(syndromes, locator, power)
        if any(_syndromes(received, parity)):
            raise UncorrectableError
    return bytes(reversed(received[parity:]))


def _syndromes(received: list[int], parity: int) -> list[int]:
    """Evaluate the codeword at the generator's roots. All zero means no damage."""
    return [_evaluate(received, _POWERS[exponent]) for exponent in range(parity)]


def _error_locator(syndromes: list[int]) -> list[int]:
    """Find the polynomial whose roots point at the damaged bytes (Berlekamp-Massey)."""
    locator, previous = [1], [1]
    errors, shift, previous_discrepancy = 0, 1, 1
    for step, syndrome in enumerate(syndromes):
        # How far off is the current locator at predicting this syndrome from earlier ones?
        discrepancy = syndrome
        for index, coefficient in enumerate(locator[1:], start=1):
            discrepancy ^= _multiply(coefficient, syndromes[step - index])
        if discrepancy == 0:
            shift += 1
            continue

        scale = _divide(discrepancy, previous_discrepancy)
        correction = [0] * shift + [_multiply(scale, coefficient) for coefficient in previous]
        size = max(len(locator), len(correction))
        updated = [
            a ^ b
            for a, b in zip(
                locator + [0] * (size - len(locator)),
                correction + [0] * (size - len(correction)),
                strict=True,
            )
        ]
        if 2 * errors <= step:
            previous, previous_discrepancy = locator, discrepancy
            errors, shift = step + 1 - errors, 1
        else:
            shift += 1
        locator = updated

    while locator[-1] == 0:
        locator.pop()
    if len(locator) - 1 != errors or 2 * errors > len(syndromes):
        raise UncorrectableError
    return locator


def _error_powers(locator: list[int], length: int) -> list[int]:
    """Return which powers of the codeword are damaged, by trying every one."""
    powers = [power for power in range(length) if _evaluate(locator, _POWERS[255 - power]) == 0]
    if len(powers) != len(locator) - 1:
        raise UncorrectableError
    return powers


def _error_value(syndromes: list[int], locator: list[int], power: int) -> int:
    """Return what to XOR into a damaged byte (Forney's formula)."""
    inverse = _POWERS[255 - power]
    evaluator = [_sum_of_products(locator, syndromes, degree) for degree in range(len(locator) - 1)]
    # In GF(256), taking the derivative keeps the odd powers and drops the even ones.
    derivative = [c if index % 2 == 0 else 0 for index, c in enumerate(locator[1:])]
    ratio = _divide(_evaluate(evaluator, inverse), _evaluate(derivative, inverse))
    return _multiply(_POWERS[power], ratio)


def _sum_of_products(a: list[int], b: list[int], degree: int) -> int:
    """Return one coefficient of the product of two polynomials."""
    result = 0
    for index in range(degree + 1):
        result ^= _multiply(a[index], b[degree - index])
    return result
