"""How much a word for a number or a scale is worth, whichever of its spellings a person or the assistant uses."""
import pytest

from core import answer

SCALES = {1e3: "k thousand tsd tausend thsd thou", 1e5: "lakh lakhs lac", 1e6: "m mn mm mio million millions mil mill mln", 1e7: "crore crores cr", 1e9: "bn b billion billions mrd milliard bln mlrd mld mds md",
          1e12: "t tn trn trillion trillions", 1e4: "万 萬", 1e8: "亿 億"}


@pytest.mark.parametrize("word,worth", [(w, v) for v, ws in SCALES.items() for w in ws.split()])
def test_what_a_scale_is_worth(word, worth):
    got = answer.read(f"Net revenue was 2.5{'' if len(word) < 3 else ' '}{word}.")
    assert got.candidates == [pytest.approx(2.5 * worth)] and got.value in (None, got.candidates[0])


ONES = "one two three four five six seven eight nine ten eleven twelve".split()
TENS = "twenty thirty forty fifty sixty seventy eighty ninety".split()


@pytest.mark.parametrize("word,n", [*zip(ONES, range(1, 13)), ("fifteen", 15), *zip(TENS, range(20, 100, 10)), ("half a", 0.5), ("a quarter of a", 0.25), ("a dozen", 12), ("a hundred", 100), ("three hundred", 300)])
def test_a_figure_in_words(word, n):
    """Nobody can say how exact "half a million" is meant, so it is never the answer's figure, and it is there to compare with."""
    for scale, worth in (("million", 1e6), ("thousand", 1e3), ("billion", 1e9)):
        got = answer.read(f"Net revenue was {word} {scale} dollars.")
        assert got.value is None and got.candidates == [pytest.approx(n * worth)], (word, scale, got)
