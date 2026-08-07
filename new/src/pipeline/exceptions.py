"""Pipeline ozel hata tipleri."""


class PipelineError(Exception):
    """Tum pipeline hatalari icin taban sinif."""


class DependencyMissingError(PipelineError):
    """Zorunlu bagimlilik eksik oldugunda firlatilir."""


class DatasetValidationError(PipelineError):
    """Veri seti yapisi veya lisans etiketi gecersiz oldugunda firlatilir."""


class ModelArtifactError(PipelineError):
    """Model artefaktlari eksik veya gecersiz oldugunda firlatilir."""


class ConfigurationError(PipelineError):
    """Config dosyalari gecersiz oldugunda firlatilir."""

