"""The app's icon: a meteor among stars."""
from PIL import Image, ImageDraw, ImageFilter


def draw(n=256):
    s = 4
    N = n * s
    k = N / 256
    im = Image.new("RGBA", (N, N), (0, 0, 0, 0))
    ImageDraw.Draw(im).rounded_rectangle((4 * k, 4 * k, 252 * k, 252 * k), 56 * k, fill=(18, 26, 44, 255))
    a, b = (206, 44), (70, 186)                                              # start of the trail (faint) and its bright end
    for blur, wide, col in ((9, 26, (70, 150, 255)), (0, 13, (255, 255, 255))):
        lay = Image.new("RGBA", (N, N), col + (0,))
        d = ImageDraw.Draw(lay)
        for i in range(200):
            t = i / 199
            r = (0.12 + 0.88 * t ** 1.5) * wide / 2 * k
            x, y = (a[0] + (b[0] - a[0]) * t) * k, (a[1] + (b[1] - a[1]) * t) * k
            d.ellipse((x - r, y - r, x + r, y + r), fill=col + (int(255 * min(1, 0.15 + t)),))
        im.alpha_composite(lay.filter(ImageFilter.GaussianBlur(blur * k)) if blur else lay)
    d = ImageDraw.Draw(im)
    for x, y, r, c in ((60, 62, 7, (255, 206, 110)), (112, 40, 4, (230, 238, 250)), (196, 128, 6, (230, 238, 250)), (160, 206, 4, (255, 206, 110)), (214, 196, 5, (230, 238, 250))):
        d.ellipse(((x - r) * k, (y - r) * k, (x + r) * k, (y + r) * k), fill=c + (255,))
    return im.resize((n, n), Image.LANCZOS)


if __name__ == "__main__":
    import sys
    draw().save(sys.argv[1])
