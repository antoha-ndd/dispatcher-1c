"""1C 8.3.16 compatibility prefix from e8tools/v8unpack, compressed verbatim.
Source: https://github.com/e8tools/v8unpack/blob/v.3.0.43/src/placeholder216.cpp
This Source Code Form is subject to the terms of the Mozilla Public License,
v. 2.0. If a copy of the MPL was not distributed with this file, You can
obtain one at https://mozilla.org/MPL/2.0/.
"""
import base64
import zlib

PREFIX = zlib.decompress(base64.b64decode(
    b"eNrtVmlQU1kWftCAgBCggwhIK4sgQcISIJDIIgoIyC7QrGIIgRARkEXZV2XfgoCAtLJoNCyRKAhEttBsjqgom4YWRRARoQ0h"
    b"NKtm3mBptVXd0zXzZ2Zq/O67937nnLtUvfvVPZfD4cQD3ADAC3yCsKDGFrSwsls9QkNDVtf3E2SFBdXBoRSwcsBpFwQA4HvB"
    b"T1xTCACChT7xXAgADEM+8SVRAECLfeLAN/zP47M8kBqyX8jv5MG0S/X0PMwNfO7/AS1AA/AFCw7QBrBggYMMB9oIkGmDUV1A"
    b"E2R6gDfoQYJMA/QiAR0ABUZwW3EcGEH8fnskFin7hfxu+zaXozl7dSHPdzF/ENQZF5d1qDSHX+/VWhFdRnUCtxHrPsdXzdu7"
    b"WtMG0mpZ1z3NtMuUeQpcxU2JMbk+m6yhR0ashY33cVan60qiRULVICgYb6ia3Iy8k9+Te5uvnZGPGal28wraXgai2TIEG1R3"
    b"MbbQopUWGNJgcDXwUbPB6kdsqwXBydKTntGbd9udOYDKQkWyXe+LfwiJjo0+tk6fiBOFKx7be3vd+bUXjPPmBWd6LztqbGX9"
    b"Baft0GpP4fGUttX7EU2TPTWt7AKvHIPBDUHoKqkGb1GQ7OAvJ3KP7pA/WOCGsPebawqrwS7PtB/yF9Q8CS9GnKf6VEeqMLZ3"
    b"v5qCxr05HdMew3ket/7rxdXXIleuPA4/qbVMNNuejY6ZRSY/oAaLFfkz66fXUNZXoAyhDs7zBx30wZWaoIhhXeit4htlyMCL"
    b"q5eE9Q4y10WaravqEtlvJ/z6A3QinohXIv1LYx9a6jJCp8elOq9Aj16/gCyeWVirly6Q9R+RIakKt3DNjML4lJYwJm3WtJHY"
    b"F+92JTSOc3Y2DfUsLDLi2u8YeI6rjd25eHJ8mXHmrmRLDbFDEk2bNaDNGtLmOjI7p2r6WySN2sEvzeDhzhUvHnWvAaP24vjN"
    b"gY42ZoBKxP7FlS6L+Hj6ps8e6thI9E+M7NaxutDCh4VlNSEUtsezluo3Ga9C14atbV+zh01sndjDpra4Tcfe90KxKlPXyc0P"
    b"W2JKHzwaWo2UHp8hK0wvUqejpW6WZhyBNDbtZlltf6ATcuKq62NJ3ZvPdhO8mxiNIeVPhkb7jzLdZNqLZk+Zhb2dEu0JPjGS"
    b"d7ALC4VXXKPY2o+EZFBGsAt05xSujJIurcl3eWrZJSmjQz8bMhAChxkH37nBmrGiePhDFGxEOSYtY1RV8fzEvoYnSVxFGpSw"
    b"vc1jShNv2T59m/lwdqmqj5SYX9Xj3HNyVbADj/URihCivr65kjauJrg+o4THOlwq1trvfeoNteN1d17Wvi6Lmp4aXhKtM+zt"
    b"chQ7oDrQtVuFlK5BWNheHUncU3ksZEB4qsejvrFKLiBZ2TEipY9gcPaA6Y4lidIPLmzbQ3mZbwyrU3SU5bYNhiODZL6fl3ZT"
    b"qUU1zPgHVGEG3VHYHFGRdmvxbAM611zVnt2itwMk6w6pQKvszu0aAKy1KUOhhdJ9k1w/xE5rE/BtFv07kq8epSSqLqkKp/4W"
    b"nmDX8CalP5l8AqBkUUXlnGV6cGIu7+pHMvBW+smE3gEtAQU8S8InC1EH//FAg6Hv8NqIVKGhjunCOiM/iydL7rRxmcNxvShC"
    b"sesRKY/8ZbYerU+VOiqlHNlzvvUcei/fAFEzZLrab305Z9GhhnehfM6DvxKtpwy8nPM0h9iXiZ10zeHc4yvkfaHWyfWmr9bS"
    b"3LpjqTN5x9xcs8nPdVlrzM6UJLymwiuTmon0xWKH3QGCmS4ONsbYsG4Ij4PAysIIWvm8fENMoBndQ/mAgqhHoJg+IB7/A5o6"
    b"2BmTXSz/kWleViHo4A0xld63+gtLrhrqledKyoT8xr2wCYm2ryxAObjw/sgw5fCjh039QqddDrXPzAs450qR1Dc9hieZyX4S"
    b"OnLFLTK+vrlJJzG1u2KP9luV2ZCsrz2zkpo81SnPzJkMWuUvkpEyr3Za7lajihSWT7u/lnhZcVZg/nFmLc1NX0hZQN49rcXm"
    b"I1pBUrfrjMx9GV0S772ka9w4Gd6PBWcYc7ycQPNwlTXbBvnDkzHKVty18Z5hrhLy3yWIuzpl0fnbeJBSQrSzlFS8lxQXoKi4"
    b"rBU6tV7cctY+r9bUtNzO6GUtHGN9I8WxSba2J3/NpOc7Sa0dh8PLRccve/+SGFfv5gk7+qCG1gSFLs5q8hdLkhMWJLMu7JeH"
    b"EH6ZKBD+VeeWY9iFFT7CzXfIcOnATBYPz6vdfNWCfCT2s5+m9G/jB1DV4zMN3DSXl7VZiEEUsgC36qtu/D7BQGkyJtjW72UH"
    b"htf7YDbUmLj4Kn9zrFiNnCZ0Sq5EYZP/gw3Tzv5IUkpSF6vB0PS6pJgVD+/ofuaYUhfjeZRWcGWRgvvOAd1TEpaXZaNKLnmH"
    b"8V9myAjnpR0zclE/B0eoDhTRsdRyTZ0G2V4nc8XKpbKO5bheXi5xiJgT3435HQ2A95ORfYe4SCffL1xRVOQKVob1S+fT91GE"
    b"ZO4m5Ipxoea3fagCkmtxoaQKb8cjsATLbUES97MNnxplEhedOXpy0fmKEV7GROqQlYUY/EPjyqXk5MbO/eGBwhbJy1C/KF22"
    b"GvTZntix+Hjs3wSBSsLIZSTl6US3mrGzSfFw2VAxi371uf3G3Za+XM62fyPHYrYyJRbwAVsf0IKDVRO0NbZyrDeYXXFbORYH"
    b"Rn23fD5gRtUBbT2w1QJH64A+3NcpXvcPX4DRHdHxjRUQ9R8budI0uMVS0HzodHLvPVgvLJ2WnnKPj6ZkIUGmSZBh/jQlmBmJ"
    b"LEHqTScpkRvRljslPALan0ZQF7so2w+ozTsmzTqrqDh15XGrOHOXbj9nV555PiHRrV6qEc3X+O2l9d/+AkR8VifiL9UZAgSB"
    b"Jeyr6XqoP1cXMYdq7OZWbRFyK5BAKCVS0qktFRTTfGIJJTG9hHwtspoaWU0k2qSQye1BUdX2pTfdnSxOUN19T7vkpJ42Mbl6"
    b"rD3O283M1QSDOU2oJqefJVGbWqIxzgS3YH+LG/6kS5nku+4mt8TU1S9WeRW23LUlkHCW5IpUe4L/1eteESdodafg3875P6wu"
    b"pOwX8hfqOgPeWyFAKOAPaizwq0U0MX+qMR3w/iJWlOQkQvIwmBNC3qOskETRb7///0tjerJfyL+ksdCvlsEh/lBlBo+MbPg0"
    b"+FMn74apWSQ+MerjEkzP9GL5e2TtC2WaH6fbBArZdm1sfPi41o0mwEYYZuE2+Fkhgyy6444sHJRM3iCfd/cNO5tmnvQQipES"
    b"xsf2X6ZrpVn+NNU8b9Y5LME2WFbR0ii5M7hxJt9N+6nIHl7ToMFTvLV6Ah/yur93fmuvoibUrY035GOrhRlstPE/ClTF4uGP"
    b"+qbaHCEs8i5MWWuR6sGmALym6brj3lw3w1drv7Ei4IVKEx5H8koiXvx66Za97BR+ht+GFf/xTKyMyBAkulvY5nL9e7wGS450"
    b"Abb0TuSbkv4Z/g4dt+Jc"
))
