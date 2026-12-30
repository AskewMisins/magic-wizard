"""Where the voices of the morning news come from. Nothing of it is part of this wizard: it's downloaded from its makers when you switch the voice on.
Every file is checked against its fingerprint (sha256). Looked up on 30 Dec 2026, licences too.

Programs: Piper (GPL-3.0, github.com/OHF-Voice/piper1-gpl) and Kokoro (Apache-2.0, huggingface.co/hexgrad/Kokoro-82M; run by kokoro-onnx, MIT).
Voices:   only ones with a clear licence that weren't trained on top of a voice for research only. That's why there's no Danish one."""

PIPER = "https://huggingface.co/rhasspy/piper-voices/resolve/b35e8d70c72a6e090b48d2886a80bce91d8a9593/"
KOKORO = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.1/"

# English: one download, several voices. There's a smaller file too (int8, 114 MB), but it takes two and a half times as long.
ENGLISH = {"af_heart": "Heart, American woman", "am_michael": "Michael, American man", "bf_emma": "Emma, British woman", "bm_george": "George, British man"}
KOKORO_FILES = [("kokoro.onnx", KOKORO + "kokoro-v1.0.onnx", 325_505_369, "beb0d1848dee9a49da392cc3df26958d46cfa35d321edf434f52949153f0df3a"),
                ("kokoro-voices.bin", KOKORO + "voices-v1.0.bin", 28_214_398, "bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d")]

# the others: language, voice, who, licence, folder there, size and fingerprint of the voice and of its settings
OTHERS = {
    "Dutch": ("nl_NL-pim-medium", "Pim", "CC0", "nl/nl_NL/pim/medium",
        63_221_984, "1e1ed370c3b60ca734e525bdcd1f05f71b42bfb0a15693f1e89c012d72052d2a",
        6288, "eaf09475a6b62191e2f3045202d63b9eb77d5f9769cf2de2f12d4d3c046bf3ac"),
    "Finnish": ("fi_FI-harri-medium", "Harri", "CC0", "fi/fi_FI/harri/medium",
        63_221_984, "315cd970fc5e3dbae98998cbe9926527196c0a3ebdc7e02e21bd9e7325fd085b",
        6079, "716ad6fd8cadcdf2f926e76d6f5ce757a93a3fe55e78077319006ea27e60777f"),
    "French": ("fr_FR-siwis-medium", "Siwis", "CC BY 4.0", "fr/fr_FR/siwis/medium",
        63_221_984, "b1d946fd68d0347155fa59bce0a018924abbef3c1561181db45ca463d83963ef",
        6369, "3b3efdbcdcae930c40d8255527170ec5c87bf05e510b67f53d75fd028df40f43"),
    "German": ("de_DE-thorsten-medium", "Thorsten", "CC0", "de/de_DE/thorsten/medium",
        63_221_984, "fd270eb3d1ebf91d763f8a0f949b1b1bebdfefaea18c3aaf8577dd34536e064f",
        6455, "e5bb7410dcbbcc0be6f4544f6bc66612b315ab5cb3099ec44bb46d860bc7cca9"),
    "Italian": ("it_IT-paola-medium", "Paola", "CC0", "it/it_IT/paola/medium",
        63_221_984, "f9b8658aa8c01f8280aa88488f6e7643a639b6225a81514c40440a01f6364a20",
        6114, "10e46e8534dd2d4051f1534ba6542f189f854454acea44a6d45ff464a83260fa"),
    "Norwegian": ("no_NO-talesyntese-medium", "Talesyntese", "CC0", "no/no_NO/talesyntese/medium",
        63_221_984, "f5f33d4e2a67cbef7cc5bab6d4b773a815e6a5cb02438509ea9b7493696f539f",
        6256, "373bcab7364e99f8ab9d4ffc79dfb7599171000e62c010d4354a3268bd2d404c"),
    "Polish": ("pl_PL-gosia-medium", "Gosia", "CC0", "pl/pl_PL/gosia/medium",
        63_221_984, "d322ded1f1daffeab41bbacd43d6f62ac83a4a5d4d63a297aa39f345f506b358",
        6131, "f0cc2f4f53d60274a79bf6ec9d8d17c02e188ae3c7cc170f6d308a97526c351b"),
    "Portuguese": ("pt_BR-faber-medium", "Faber, from Brazil", "CC0", "pt/pt_BR/faber/medium",
        63_221_984, "75e913eb463db0b6ac7ddf68d3e4c9ac19ace36dc3b710a81039b448352b8ffc",
        6257, "6b6801319e5a70aa4d75c63343515f55d1cd671ecd1ac511586bc16216812261"),
    "Spanish": ("es_ES-davefx-medium", "Davefx, from Spain", "CC0", "es/es_ES/davefx/medium",
        63_221_984, "d2c9224e122321aac3c33343957fff4d0f465226cb74c66b0f520ca3f8c0dd07",
        6175, "7d82d069eccca0f87963bd23c33166fe1ef6d24a6b231543931bfe692397f256"),
    "Swedish": ("sv_SE-nst-medium", "NST", "CC0", "sv/sv_SE/nst/medium",
        63_104_526, "df011f56825a59dd1efc080c38a65a1ef70407e60f63050e9246f43a3d7e471e",
        4157, "d45dd74cbb4eca58694bf04a97e243044092476f28a55ae26424f0653086980a"),
}
CREDIT = "Voices by Piper (the French one from the SIWIS recordings of the University of Edinburgh; the French, Italian, Polish and Portuguese ones started from NVIDIA's Hi-Fi TTS, CC BY 4.0) and Kokoro by hexgrad."

IMAGE = "python:3.12-slim-bookworm"
PROGRAMS_MB = 140                                  # to download: Python itself and the programs below
PROGRAMS = """
attrs==26.1.0 --hash=sha256:c647aa4a12dfbad9333ca4e71fe62ddc36f4e63b2d260a37a8b83d2f043ac309
cffi==2.1.1 --hash=sha256:c1453022f490d2459a11819d83ad1d586e9ff65a12ac3e705ffebd46d3685dcf --hash=sha256:68e62fe11f30d5ca8289242866f0a5291402d8529ca2178ab8afc5c9694ae890
cloudpickle==3.1.3 --hash=sha256:1654f4f18e416447210a63c5c25a135d65a292156aa5fa519dfa4baf7726dddb
dlinfo==2.0.0 --hash=sha256:b32cc18e3ea67c0ca9ca409e5b41eed863bd1363dbc9dd3de90fedf11b61e7bc
espeakng-loader==0.2.4 --hash=sha256:08721baf27d13d461f6be6eed9a65277e70d68234ff484fd8b9897b222cdcb6d --hash=sha256:d1e798141b46a050cdb75fcf3c17db969bb2c40394f3f4a48910655d547508b9
flatbuffers==26.12.11 --hash=sha256:d66fbef33012bcb895eed8254f91ced8c3d5ef4ed6019ae3fe96195edd53e6b3
joblib==1.6.0 --hash=sha256:3dbbf9f6e4b592a2357b854608e980fe6390d131d7a82f011a377ef2ebef7aba
kokoro-onnx==0.6.1 --hash=sha256:50c8de4950d601df41428ee5462a48c8a78bef441bf671f2492e070ef44d8a32
numpy==2.5.5 --hash=sha256:704d819265e5d1064d932968e9ee85fff2103ccc78c05b878c06943ba27b8507 --hash=sha256:a0750f2156d53446caca85663d0b65d67214e1664b9050454a731ea1418d176a
onnxruntime==1.32.0 --hash=sha256:99e1074c4b2197accd5073052a465361be17b89c093b8ffb6e6bd8f986c52df8 --hash=sha256:e36c187006e7a7c8b8d6d57f1a209dd63f52430dca6c282b177718ad6b841054
packaging==26.4 --hash=sha256:81383611a09c1bc0b08b76e0fd5829d7c6824c65b27a6aee339da133f4233ea2
pathvalidate==3.3.1 --hash=sha256:5263baab691f8e1af96092fa5137ee17df5bdfbd6cff1fcac4d6ef4bc2e1735f
phonemizer==3.6.0 --hash=sha256:efb0703d3204f334756cafc9c97390c588446469c69214af4092836ca128cbab
piper-tts==1.9.2 --hash=sha256:d6a62533362dc536efba5a71723a53c12676466904bea0ffe0d9e731b2e212a5 --hash=sha256:1105913940446b371c4561a2ddbb06b13aacacaa60cffb1301a2ac982780545e
protobuf==7.37.1 --hash=sha256:c494ba8431716cae99d878cf5c7bacb778e4037b0da3c9b060e93e799705801b --hash=sha256:bd78ca54d30a0569dafd4230d20891906145c06a98343e83bf71b186fca81417
pycparser==3.12 --hash=sha256:a076f3f489b39b43ed13563a1dafe42447445bec2e294154ec5c57fcdda4c85e
soundfile==0.14.0 --hash=sha256:e85724a90bc99a6e8062c0b4ddf725f53b2a3b70afd4da875e9d2cfc4e92f377 --hash=sha256:1e38bac1853412871318e82a1ba69a8be677619b56025bbfcccdb41b6cafe82d
soxr==1.2.0 --hash=sha256:51ac141ec3da8a540d6c2117d35e64f17d42f16f97961b7e82334504dbfaf2fb --hash=sha256:299ed264506711bd5d032eb287257f8e1dbd288d6abe9da459e6dd67280eed68
typing-extensions==4.16.0 --hash=sha256:481caa481374e813c1b176ada14e97f1f67a4539ce9cfeb3f350d78d6370c2e8
"""
