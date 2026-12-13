class EngineError(Exception):
    """An error the caller can fix; its message is shown as is."""


class ConfigError(EngineError):
    pass


class SourceError(EngineError):
    pass


class LegUnavailable(EngineError):
    """A search leg cannot run now; the answer names it instead of failing."""


class NoteRefused(EngineError):
    """A session note that is not stored; the message says why and never repeats the note."""
