"""Data-access exceptions raised by ModelServices and mapped to HTTP codes by controllers."""


class RecordNotFoundException(Exception):
    pass


class RecordExistsException(Exception):
    pass
