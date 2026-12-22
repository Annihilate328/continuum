"""Continuum F1. Both images use the same mark and need no installed fonts."""

_MARK = (
    b'<path fill="#AB174F" fill-rule="evenodd" d="M69 35.2 56.4 50.9C43 38.4 23.5 47 23.5 64.3C23.5 81.1 42.8 90.5 60.6 75.2V99.9C35 112 3 95.4 3 64.3C3 29.9 42.6 11.6 69 35.2Z"/>'
    b'<path fill="#EA3B51" fill-rule="evenodd" d="M60 54.5 73.3 38.2C80.2 29.7 88.9 25.2 98.7 25.2C117.4 25.2 131 41.7 131 63.1C131 84 117.8 103.3 101 103.3C95.2 103.3 91.5 100.2 91.5 95.1C91.5 90.6 93.4 88.2 97.4 85.6C106.1 80.1 110.7 73.5 110.7 63.1C110.7 52.8 104.5 45 96.2 45C87.2 45 81.9 51.4 80.8 61L76.9 102H56Z"/>'
)

FAVICON = (
    b'<svg xmlns="http://www.w3.org/2000/svg" width="128" height="128" viewBox="0 -3 134 134" role="img"><title>Continuum</title>'
    + _MARK + b'</svg>'
)

LOGO = (
    b'<svg xmlns="http://www.w3.org/2000/svg" width="627.82" height="128" viewBox="0 0 627.82 128" role="img"><title>Continuum</title><g transform="translate(1.92 1.92) scale(0.97)">'
    + _MARK
    + (
        b'</g><g transform="translate(147.82 21)"><g fill="#141D31" fill-rule="evenodd">'
        b'<path transform="translate(0 0)" d="M63.5 24.3C57.2 13.7 47.6 8 33.4 8C13.7 8 0 22.9 0 43C0 63.1 13.7 78 33.4 78C47.5 78 57.7 71.8 63.8 60.9L52.2 54.1C48.6 61.2 42.1 65.2 33.7 65.2C22.2 65.2 14.1 56 14.1 43S22.2 20.8 33.7 20.8C42.1 20.8 48.1 24.7 51.9 31.1Z"/>'
        b'<path transform="translate(64.2 0)" d="M26.2 25.2C11.1 25.2 0 36.6 0 51.7C0 66.6 11.1 78 26.2 78C41.4 78 52.4 66.6 52.4 51.7C52.4 36.6 41.4 25.2 26.2 25.2ZM26.2 36.8C34 36.8 39.3 42.8 39.3 51.7S34 66.4 26.2 66.4S13.1 60.6 13.1 51.7S18.4 36.8 26.2 36.8Z"/>'
        b'<path transform="translate(122.6 0)" d="M0 26.4H12.5V32.9C15.7 28 21.3 25.2 28 25.2C39.8 25.2 47.1 33.1 47.1 46.2V76.9H34.1V48.1C34.1 40.9 30.5 37 24.2 37C17.9 37 13 41.8 13 49.6V76.9H0Z"/>'
        b'<path transform="translate(173.5 0)" d="M0 26.4H8.2V13.9L21.1 10.9V26.4H34.3V37.6H21.1V58.5C21.1 64.1 23.6 66.1 28.6 66.1C30.4 66.1 32.7 65.7 34.3 65.1V76.2C32.2 77.2 28.7 77.8 25.4 77.8C14.1 77.8 8.2 71.9 8.2 60.5V37.6H0Z"/>'
        b'<path transform="translate(213.7 0)" d="M7.5 4.4A7.65 7.65 0 1 1 7.5 19.7A7.65 7.65 0 1 1 7.5 4.4ZM1 26.4H14V76.9H1Z"/>'
        b'<path transform="translate(236 0)" d="M0 26.4H12.5V32.9C15.7 28 21.3 25.2 28 25.2C39.8 25.2 47.1 33.1 47.1 46.2V76.9H34.1V48.1C34.1 40.9 30.5 37 24.2 37C17.9 37 13 41.8 13 49.6V76.9H0Z"/>'
        b'<path transform="translate(290.8 0) translate(47.1 103.2) rotate(180)" d="M0 26.4H12.5V32.9C15.7 28 21.3 25.2 28 25.2C39.8 25.2 47.1 33.1 47.1 46.2V76.9H34.1V48.1C34.1 40.9 30.5 37 24.2 37C17.9 37 13 41.8 13 49.6V76.9H0Z"/>'
        b'<path transform="translate(345.6 0) translate(47.1 103.2) rotate(180)" d="M0 26.4H12.5V32.9C15.7 28 21.3 25.2 28 25.2C39.8 25.2 47.1 33.1 47.1 46.2V76.9H34.1V48.1C34.1 40.9 30.5 37 24.2 37C17.9 37 13 41.8 13 49.6V76.9H0Z"/>'
        b'<path transform="translate(401.2 0)" d="M0 26.4H12.4V32.6C15.5 28.1 20.5 25.2 26.9 25.2C34.2 25.2 39.5 28.5 42.2 33.9C46.1 28 51.6 25.2 58.7 25.2C70.3 25.2 77.2 32.7 77.2 45.7V76.9H64.2V48.5C64.2 40.8 61 37 55.1 37C49 37 45 41.5 45 48.5V76.9H32.1V48.5C32.1 40.8 28.9 37 23 37C17 37 13 41.5 13 48.5V76.9H0Z"/></g></g></svg>'
    )
)


# 48 px raster of FAVICON for Windows WM_SETICON (PNG in an icon resource).
FOLDER_ICON = (
    b'iVBORw0KGgoAAAANSUhEUgAAADAAAAAwCAYAAABXAvmHAAADtUlEQVR4AexXS5LTMBCVAgtmBSwY4AacAagivgCExZwnyXmyIHCB'
    b'mCpgw0GAYcOSBSDea0uObOvjxImnpsopdyS3pO73ulu2NVO3/DcRuOkEThmYMjAwAlMJDQzg4OVTBgaHcKCB3hnYPFnMN4/f7KwY'
    b'tE25fL3knEPwfHu5mFOuX7zdWTFsfz5fLCl9bGUJEBTBKmN2MDi3gqZ1ab3iHM7dgExrtHHrQN8xekfBoG93bmCLAjImRyRKwALf'
    b'ERQcHHYBAEnQRnshAXmg28Ode0eEpDuDUAQJ0LkFzshg2hEXSNCGT4LgCegIa4qkQyQ6BMQhnR/jJbDm6vu2pHoIeK6nkARbXzoE'
    b'GDV/wqC+MSuuPwV42qFgX3AvsivSICClI+oT/AH81fWHNdN+bNlEUMiTy43VBAR8v9IpldZFLQCKrEmknVHeEzzvQ2mn3pPyrzYF'
    b'RcMWxRsLdmFz6QZqAk6RbAH86sf7gnVdC6JMsNBrrC0pvEer2ummzhMBfvn5XfH007akPPqyXVN6kKizsCeQiz7B2w3pgWh0QaKg'
    b'UMm6Rxt9iiHia4LGnM5FElAyGGjSlxCQ8knNQ2oZ8dQUf4zgU3XPCMfAOzsk6Pqh1pWREAhN8HVVSfia8/ctwWwWKgJaR1PNDXko'
    b'XEQ/bg/GbImgl76QqZ4E0nZubPTPTH1MOJcgVRlIzDrDUDaqzufdf+qV6wdasZMnkCqvgFWrkujY/lmbPIETu+9T185lai85OxUB'
    b'YyQdbmGrncsHXkt57lt+gsBHNpMVgdkstVkUnkS7viS+Plss4Xjwlal/5Ta4ELAvqVQWlJDInLT4Qvz12zS/i1pUnOOWunGbexFy'
    b'sn1PKCFAhdJ6LW3qT+sVQYrwjOykOisb2EiCT5l2Y33Ao/5rPzWBXlmgF5AQoDwjO1GqrtX7F1qlfi5yoTn8+MPGrcGF5lDnvwhr'
    b'AhwAsHwWZOLp/wgeVutAoB+8/OhzQoOAZAEfbhwYU/qCJyY/+rxvEKBCPtwGkHhwQStRiT0ospGnRXyhFmx96RDgoJDQujOZY6cW'
    b'+7zPmiX40P4JEqA1lhMOJxqPz+ym4vw+gvrtZMCC6ug9e3Jys/M8ddWNEqiGlWI2PCJJR1hTPrynVgAalNg7ANFdc43a/+hHgLsj'
    b'536o2csScNMtER4ZtRBiiVnhPYRjBTdZTGJRpJ5rAFZbKdDKWdn5j7W9CbQNSInhjMy2PTbm/dEExgSZ8jURCEZnROWUgRGDHXQ1'
    b'ZSAYlhGVtz4D/wEAAP//M9uGNQAAAAZJREFUAwCPeuFwTV6TFAAAAABJRU5ErkJggg=='
)
