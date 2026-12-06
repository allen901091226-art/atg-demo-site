"""Add the three parser-blocking snippet hooks to the existing public HTML."""
import argparse
from pathlib import Path
from urllib.parse import urlsplit


def integrate(html, origin):
    parsed = urlsplit(origin)
    if parsed.scheme != 'https' or not parsed.hostname or parsed.path not in ('','/') or parsed.query or parsed.fragment or parsed.username or parsed.password:
        raise ValueError('Use only the admin HTTPS origin, without a path or credentials.')
    origin = origin.rstrip('/')
    if any(c in origin for c in ('"',"'",'<','>','&')):
        raise ValueError('Invalid origin')
    if 'data-atg-managed=' in html:
        raise ValueError('Snippet hooks are already installed.')
    for tag in ('</head>','<body>','</body>'):
        if html.count(tag) != 1:
            raise ValueError('Expected exactly one '+tag)
    def script(slot):
        return '<script data-atg-managed="'+slot+'" src="'+origin+'/public/snippet/'+slot+'.js"></script>'
    html=html.replace('</head>',script('head')+'\n</head>')
    html=html.replace('<body>','<body>\n'+script('body_start'))
    return html.replace('</body>',script('body_end')+'\n</body>')


if __name__ == '__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('admin_origin')
    parser.add_argument('--source',default='index.html')
    parser.add_argument('--output',default='index.integrated.html')
    args=parser.parse_args()
    Path(args.output).write_text(integrate(Path(args.source).read_text(),args.admin_origin))
