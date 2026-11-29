"""Generate a dimensioned synthetic drawing fixture for local vision smoke tests."""
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

root = Path(__file__).resolve().parents[1]
im = Image.new('RGB', (1800, 1150), 'white')
d = ImageDraw.Draw(im)
font_path = 'C:/Windows/Fonts/arial.ttf'
font = lambda n: ImageFont.truetype(font_path, n)
ink = '#182c43'
d.rectangle((30,30,1770,1120), outline=ink, width=3)
d.text((70,60), 'SWISSNC TEST-001  |  STEPPED PIN - HEAD1 PROFILE', font=font(40), fill=ink)
d.text((70,120), 'Synthetic software test drawing - not a production part', font=font(27), fill=ink)
x0, x1, x2, y = 250, 1050, 1450, 450
r1, r2 = 80,120
d.polygon([(x0,y-r1),(x1,y-r1),(x1,y-r2),(x2,y-r2),(x2,y+r2),(x1,y+r2),(x1,y+r1),(x0,y+r1)], outline=ink, width=4)
for x in range(160,1540,35): d.line((x,y,x+18,y), fill='#7c8794', width=2)
def dimension(a,b,h,label):
    d.line((a,580,a,h+15),fill=ink,width=2); d.line((b,580,b,h+15),fill=ink,width=2)
    d.line((a,h,b,h),fill=ink,width=2)
    d.polygon([(a,h),(a+15,h-6),(a+15,h+6)],fill=ink)
    d.polygon([(b,h),(b-15,h-6),(b-15,h+6)],fill=ink)
    d.text(((a+b)/2-90,h-40),label,font=font(28),fill=ink)
dimension(x0,x1,650,'1.000 +/- .001')
dimension(x0,x2,740,'1.500 +/- .001')
d.text((400,260),'DIA .200 +/- .001',font=font(30),fill=ink)
d.line((630,307,630,y-r1),fill=ink,width=2)
d.text((1070,230),'DIA .300 +/- .001',font=font(30),fill=ink)
d.line((1220,276,1220,y-r2),fill=ink,width=2)
d.text((180,180),'Z0 = finished front face',font=font(28),fill=ink)
d.line((250,222,250,y-r1),fill=ink,width=2)
d.text((1100,790),'+Z into bar -->',font=font(28),fill=ink)
lines = [
    'UNITS: INCHES     MATERIAL: 440C STAINLESS, ANNEALED',
    'RAW BAR: DIA .375 +/- .0005. Raw front protrusion: .030 before facing.',
    'HEAD1 SCOPE: face Z0; DIA .200 from Z0 to Z1.000; DIA .300 from Z1.000 to Z1.500.',
    'Only the specified HEAD1 turned profile is required. Cut-off and HEAD2 are separate operations.',
    'Drawing revision A. Linear tolerances +/- .001 unless explicitly stated. No holes or threads.'
]
for i,line in enumerate(lines): d.text((70,865+i*44),line,font=font(25),fill=ink)
im.save(root / 'examples/simple_step_drawing.png')
print('Created examples/simple_step_drawing.png')
