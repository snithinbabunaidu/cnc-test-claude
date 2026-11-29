"""Normalize dimension units before inch-only planning and verification."""
from .schemas import Dim, RequirementsManifest


def inches(manifest: RequirementsManifest) -> RequirementsManifest:
    result = manifest.model_copy(deep=True)
    def convert(d):
        if d is not None and d.unit == 'mm':
            d.value /= 25.4
            d.plus /= 25.4
            d.minus /= 25.4
            d.unit = 'in'
            d.note = (d.note or '') + ' Converted from mm to inches by SwissNC.'
    convert(result.stock_diameter)
    convert(result.overall_length)
    for feature in result.features:
        for name in ('z_start', 'z_end', 'diameter', 'diameter_end', 'length', 'radius', 'depth'):
            convert(getattr(feature, name))
        if any(getattr(feature, name) and not 0 <= getattr(feature, name).value <= 8 for name in ('z_start', 'z_end')):
            raise ValueError(f'{feature.id}: Z dimensions must be within the 0 to 8 inch stock model using +Z into the bar.')
        if feature.z_start and feature.z_end and feature.z_end.value < feature.z_start.value:
            raise ValueError(f'{feature.id}: Z end precedes Z start; check the coordinate convention.')
    if result.unit == 'mm':
        result.extraction_notes.append('Input drawing is metric. All linear dimensions converted to inches; generated NC uses G20.')
    result.unit = 'in'
    return result
