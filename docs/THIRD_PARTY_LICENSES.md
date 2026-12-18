# Third-party license audit

Scope: the Cutonaut source tree, its Python distribution, and the Windows package set pinned in [requirements-win311.txt](../requirements-win311.txt). The inventory uses installed distribution metadata and license notices, the exact build-system pin, and runtime inspection of the local FFmpeg and PyAV binaries. No third-party binaries, fonts, model weights, or vendored libraries were found among the tracked files. The Cutonaut wheel declares dependencies; it does not bundle them. A frozen application, wheelhouse, container, or installer that redistributes these dependencies needs its own review of the exact artifacts and their notices.

## Python dependencies

| License or notice | Packages in the pinned set | Finding |
| --- | --- | --- |
| MIT | anyio, attrs, CTranslate2, faster-whisper, filelock, h11, iniconfig, jsonschema, jsonschema-specifications, ONNX Runtime, pluggy, pytest, PyYAML, referencing, rpds-py, setuptools, truststore | Permissive source terms. CTranslate2 and other binary wheels can contain additional components. |
| BSD-3-Clause | Click, Colorama, fsspec, httpcore2, httpx2, idna, protobuf; PyAV source | Permissive source terms. Check the PyAV binary separately. |
| BSD-2-Clause | Pygments | Permissive. |
| BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0 | NumPy | Permissive terms in distribution metadata. The inspected Windows wheel also contains OpenBLAS and the Microsoft C++ runtime DLL; use the wheel's notices and applicable runtime terms when redistributing. |
| Apache-2.0 | FlatBuffers, hf-xet, huggingface-hub, tokenizers | Permissive with notice and other license obligations. |
| Apache-2.0 OR BSD-2-Clause | packaging | Dual-licensed upstream; either option is available. |
| MIT | uniseg 0.10.1 | Permissive code terms. Preserve the accompanying Unicode data notices. |
| MIT-CMU | Pillow | Permissive source terms. Preserve the upstream notice and check bundled codec notices for the chosen wheel. |
| PSF-2.0 | typing-extensions | Permissive. |
| MPL-2.0 AND MIT | tqdm | Keep the upstream notices and observe MPL file-level obligations. MPL section 3.3 allows distribution with a secondary license when the covered files qualify. [MPL 2.0](https://www.mozilla.org/en-US/MPL/2.0/) |
| NVIDIA proprietary terms | nvidia-cublas-cu12, nvidia-cuda-nvrtc-cu12, nvidia-cudnn-cu12 | **Incompatible with relicensing these binaries under AGPL.** The CUDA extra obtains separate upstream packages. Distribution of those binaries is subject to the applicable NVIDIA terms. [CUDA 12.9 EULA](https://docs.nvidia.com/cuda/archive/12.9.0/eula/index.html) · [cuDNN terms](https://docs.nvidia.com/deeplearning/cudnn/latest/reference/eula.html) |

## Unicode segmentation migration

Cutonaut uses `uniseg==0.10.1` for the default extended grapheme cluster rules of Unicode 16.0.0. The compiler and rasterizer use the same boundary function. CEP offsets remain Unicode code-point offsets. Unicode 18.0 and 16.0 can disagree on boundaries. For example, `a\u05C8` now has boundaries 0, 1, 2 instead of 0, 2. The offline conformance fixture is the unmodified Unicode 16.0.0 GraphemeBreakTest, with the Unicode notice alongside it. [uniseg release](https://pypi.org/project/uniseg/0.10.1/) · [UAX #29 revision 45](https://www.unicode.org/reports/tr29/tr29-45.html) · [Test data](../tests/fixtures/unicode-16.0.0/GraphemeBreakTest.txt) · [Unicode license](../tests/fixtures/unicode-16.0.0/LICENSE.txt)

The former direct dependency `regex==2026.12.10` has been removed. The historical release declared `Apache-2.0 AND CNRI-Python`. Its sdist notice matched the inspected Windows wheel notice and attributes inherited code to CNRI's Python 1.6 license. No compatible grant for those inherited files was established. This issue still applies if a downstream artifact independently bundles that regex release. [Exact regex release](https://pypi.org/project/regex/2026.12.10/) · [FSF license list](https://www.gnu.org/licenses/license-list.html#PythonOld) · [SPDX CNRI-Python](https://spdx.org/licenses/CNRI-Python.html)

## Local installation and distribution

| Delivery | License review |
| --- | --- |
| Use on a user's machine | A user obtaining dependencies directly from their publishers does not receive copies of those dependencies from Cutonaut. They use those artifacts under the upstream terms. The Python import remains relevant to a combined-work assessment if the integrated software is later conveyed. Separate installation is not a compatibility ruling. |
| Cutonaut source or dependency-only wheel | Review the contents actually conveyed. The Cutonaut wheel declares external packages and contains Cutonaut code and its license. It does not ship upstream wheels or native binaries. Review aggregation and corresponding-source questions separately for any combined distribution. |
| Standalone executable, offline installer, wheelhouse or distributed image | The party supplying the artifact also supplies its embedded third-party copies. Review the exact build, bundled files, copying permissions and source obligations. A subprocess, separate layer or separate directory is not sufficient on its own to establish that components form a mere aggregate. |
| Hosted or network-facing deployment | If users interact remotely with a modified AGPL-covered version, address the section 13 source offer for that version. This question is separate from shipping copies of a Docker image. |

See [AGPLv3 sections 1, 2, 5, 6 and 13](../LICENSE) and the [GNU FAQ on aggregation](https://www.gnu.org/licenses/gpl-faq.html#MereAggregation).

## Requirements for future release artifacts

1. **Inventory what recipients get.** Record versions, origin URLs, hashes and license notices for each target artifact, including native DLLs and shared libraries inside wheels, embedded Python, codecs, fonts, model weights and Docker base-image packages. For Docker, inspect every distributed final-image layer since files removed by a later layer can still be present in an earlier one.
2. **Verify permissions for the actual artifacts.** If a downstream bundle independently adds the former regex dependency, resolve its CNRI grant before distributing a combined work containing it. Review the PyAV wheel's x264/x265 terms and matching source. Verify upstream grants for exact NVIDIA, Intel and Microsoft binaries, along with any font or model redistributions. Keep the affected artifact unpublished while a required grant or source obligation remains unresolved. Local support for CUDA, NVENC, Faster Whisper and PyAV remains available.
3. **Ship notices and source by an applicable license route.** Preserve copyrights, license texts, notices, and attribution. Provide Corresponding Source for covered binaries as required, including the applicable patches and build/install scripts, and record how recipients obtain it. For FFmpeg, record configure flags, codec versions and terms. Exclude builds that FFmpeg marks nonredistributable. [FFmpeg licensing](https://ffmpeg.org/legal.html)
4. **Distinguish download-only installers from bundled installers.** Record which components the installer obtains directly from upstream and which it carries, mirrors, or caches for recipients. For redistributed Docker images, apply the review to the actual published image by digest. Publishing only a Dockerfile that lets the user fetch dependencies has a different conveyed artifact.
5. **Verify the final package.** Retain the artifact inventory, evidence supporting each grant, notice bundle, source locations and unresolved issues per release. Test representative CPU and GPU workflows for the options the artifact advertises, including optional codecs and ASR where supplied.

## Native binaries and assets

- **FFmpeg CLI.** Cutonaut invokes separately installed `ffmpeg` and `ffprobe` as subprocesses. The tested Gyan FFmpeg 7.1 Essentials build has `--enable-gpl --enable-version3` and includes x264, x265, and Rubber Band. A build's flags and included libraries determine its terms. AGPL section 13 permits combination with GPLv3 while preserving each license on its covered part. GPLv2-only code cannot use this permission. FFmpeg `--enable-nonfree` builds are not redistributable under FFmpeg's stated terms. [FFmpeg licensing](https://ffmpeg.org/legal.html) · [FFmpeg build and codec documentation](https://ffmpeg.org/general.html) · [AGPLv3, section 13](../LICENSE)
- **PyAV 18.1.1 Windows wheel.** The BSD-3-Clause metadata describes the PyAV source. The installed wheel includes FFmpeg DLLs plus x264 and x265 DLLs. Its `avcodec_license()` reports LGPL version 3 or later and its configuration enables both codecs. **Redistribution terms for this exact binary combination remain unresolved.** The runtime string and PyAV metadata alone do not establish the downstream permissions or corresponding-source obligations for the codecs. Use the upstream issue and exact artifact provenance for a redistribution review. [PyAV installation documentation](https://github.com/PyAV-Org/PyAV/blob/master/docs/overview/installation.rst) · [Upstream wheel licensing discussion](https://github.com/PyAV-Org/PyAV/issues/2270)
- **CTranslate2 4.7.1 Windows wheel.** The source is MIT. The inspected wheel also contains `cudnn64_9.dll` and Intel's `libiomp5md.dll`. The MIT metadata does not grant redistribution rights for those DLLs. The applicable Intel notice and grant were not established from the inspected wheel metadata; any bundle needs to verify both runtimes independently. [CTranslate2 source license](https://github.com/OpenNMT/CTranslate2/blob/v4.7.1/LICENSE)
- **Fonts.** The renderer uses locally installed Arial or Segoe UI, or DejaVu Sans. Windows font files have separate redistribution restrictions; DejaVu has its own notices and terms. [Microsoft font redistribution FAQ](https://learn.microsoft.com/en-us/typography/fonts/font-faq) · [DejaVu license](https://github.com/dejavu-fonts/dejavu-fonts/blob/master/LICENSE)
- **ASR models.** The two example model cards list MIT. Check the terms for any other locally provided weights. Model weights are not part of the Cutonaut distribution. [Small model](https://huggingface.co/Systran/faster-whisper-small) · [Large-v3-turbo model](https://huggingface.co/dropbox-dash/faster-whisper-large-v3-turbo)

The findings above apply to the pinned set and the inspected Windows artifacts. They do not certify every transitive native library, other platform builds, or rights beyond copyright licenses. Existing upstream notices remain with their corresponding components.

For adaptive ASR, the pinned Faster Whisper code is MIT. Systran’s converted Tiny and Small weight cards separately list MIT. Cutonaut accepts local weights and the feature adds no model distribution or package dependency. [Faster Whisper 1.2.1 source license](https://github.com/SYSTRAN/faster-whisper/blob/v1.2.1/LICENSE) · [Tiny weights](https://huggingface.co/Systran/faster-whisper-tiny) · [Small weights](https://huggingface.co/Systran/faster-whisper-small)
