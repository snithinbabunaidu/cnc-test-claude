"""DXF drawings: their dimensions, text and units. The part's geometry is not interpreted."""
from .drawing import Dimension, DxfDrawing, read_dxf

__all__ = ["Dimension", "DxfDrawing", "read_dxf"]
