"""Small text normalization rules shared by storage and presentation."""


def uppercase_initial(value: str) -> str:
    """Uppercase the first Unicode letter, retaining the remaining source casing."""
    value = value.lstrip()
    for index, character in enumerate(value):
        if character.isalpha():
            return value[:index] + character.upper() + value[index + 1 :]
    return value
