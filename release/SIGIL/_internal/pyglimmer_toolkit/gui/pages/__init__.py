# Re-export page classes for easy import
from .detect_page import DetectPage
from .pipeline_page import PipelinePage
from .test_page import TestPage
from .settings_page import SettingsPage

__all__ = ["DetectPage", "PipelinePage", "TestPage", "SettingsPage"]