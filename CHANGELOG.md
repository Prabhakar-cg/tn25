# Changelog

## [0.3.0](https://github.com/Prabhakar-cg/tn25/compare/v0.2.0...v0.3.0) (2026-12-04)


### Features

* **counter:** M5 real printers ([38acbae](https://github.com/Prabhakar-cg/tn25/commit/38acbaebb0a8e745247685bec7427eb69d1300a2))
* **counter:** M5 real printers (ESC/POS, network and Windows raw, print queue) ([b8618d7](https://github.com/Prabhakar-cg/tn25/commit/b8618d7f6641dd9c89e151e5d73356cfae4b0a87))
* **counter:** owner control and shift close (M4) ([7bd1fca](https://github.com/Prabhakar-cg/tn25/commit/7bd1fcac94a484f85031fca2524f2b51367ba9a9))
* **counter:** owner control and shift close (M4) ([0dbc9ed](https://github.com/Prabhakar-cg/tn25/commit/0dbc9ed5516ba169719a0f1019a955923f90a5fc))
* **dashboard:** bills and GST summary CSV exports (T630-T632) ([afb41df](https://github.com/Prabhakar-cg/tn25/commit/afb41df67b1e12c8710f61529d787eaae2eb4097))
* **dashboard:** CSV exports, menu import and owner page polish (M6 part B) ([b3a7d96](https://github.com/Prabhakar-cg/tn25/commit/b3a7d9678ffe60b8f50085dda47d0313ff7c9fe9))
* **dashboard:** menu import from a CSV file with preview (T640) ([03db1da](https://github.com/Prabhakar-cg/tn25/commit/03db1dad45f10f8c838661a1be0b546df0e2d999))
* **dashboard:** owner dashboard and audit list (M6 part A) ([00e7c71](https://github.com/Prabhakar-cg/tn25/commit/00e7c71f9f51f0b518f897cc01b258a68adcf7ae))
* **dashboard:** owner dashboard and audit list (M6 PR A) ([32f32a3](https://github.com/Prabhakar-cg/tn25/commit/32f32a3d4920f3ba5572179bf55005afe13e80a1))
* **dashboard:** owner pages polish and the M6 part B trial (T641, T650) ([0e1b21f](https://github.com/Prabhakar-cg/tn25/commit/0e1b21f6a0764474c91b521886e7a5b52cd356a7))


### Bug Fixes

* **counter:** address the M4 review ([677a706](https://github.com/Prabhakar-cg/tn25/commit/677a7062c94dd731415ef33010f3976bb5da4450))
* **counter:** close a shift left open past its day before billing ([0a2c2c6](https://github.com/Prabhakar-cg/tn25/commit/0a2c2c6e39445d7a5488e8d23522a73372e5f59b))
* **counter:** close a shift left open past its day before billing ([c0abe6d](https://github.com/Prabhakar-cg/tn25/commit/c0abe6d41ec5a90f541ce28b6250cf7caf8fa21c))
* **counter:** keep the billing screen at full height when nothing failed to print ([cd1c1a2](https://github.com/Prabhakar-cg/tn25/commit/cd1c1a2098912f360a71584ab6c8017fce73d079))
* **counter:** M5 review fixes (Pillow 13, printer safety, audit) ([16f9dd7](https://github.com/Prabhakar-cg/tn25/commit/16f9dd76056ecd6384c8d239ccf187921daf06e6))
* **counter:** Sync now resends records the server refused ([d940260](https://github.com/Prabhakar-cg/tn25/commit/d9402609f3b7e6b1c3b9eb3a4b398b44bd316d0f))
* **dashboard:** menu import rejects empty variant prices and overlong names ([e9159d4](https://github.com/Prabhakar-cg/tn25/commit/e9159d4c725abd2172b64fd759ef08dfa015b080))
* **dashboard:** review points on exports and menu import ([abfd5af](https://github.com/Prabhakar-cg/tn25/commit/abfd5af90d5466d32010f99b364c3dae45c37dc7))
* **dashboard:** review points on the audit list and the refresh ([13c2bc9](https://github.com/Prabhakar-cg/tn25/commit/13c2bc9b86b492350c3a0501b29d7e68eed905cc))
* **dashboard:** show the variant name on its price change in the audit list ([b9becbf](https://github.com/Prabhakar-cg/tn25/commit/b9becbf9ddbb30444eae3ed6825f779492ed8d26))
* match CodeRabbit's path globs and file limit in the pre-PR check ([a8996ef](https://github.com/Prabhakar-cg/tn25/commit/a8996ef8853900ee2f5b43315b3d99dcb76bfb17))


### Performance Improvements

* **counter:** hash an owner PIN once per approval ([76cacb1](https://github.com/Prabhakar-cg/tn25/commit/76cacb11076e2b889458eaf2c36406ced51a0c78))
* **counter:** hash an owner PIN once per approval ([a67b98a](https://github.com/Prabhakar-cg/tn25/commit/a67b98af12791324389b329000ffed5492953f9f))

## [0.2.0](https://github.com/Prabhakar-cg/tn25/compare/v0.1.0...v0.2.0) (2026-12-02)


### Features

* **billing:** bills, numbering and power-cut safety (T211-T213) ([bb8e676](https://github.com/Prabhakar-cg/tn25/commit/bb8e67679a2ce09db6c50028ab716c38b6c37bd6))
* **billing:** M2 task list and bill arithmetic ([e88ee76](https://github.com/Prabhakar-cg/tn25/commit/e88ee76ff4be8db13ec2cc6929cd59455214bc3a))
* **core:** add Django skeleton with server and counter modes ([0ca7e7c](https://github.com/Prabhakar-cg/tn25/commit/0ca7e7c4018ca7359b2c1c77c3af297f0022d921))
* **counter:** cashier sign-in, shift, billing screen, cash pay and print (T220-T226) ([6299bdf](https://github.com/Prabhakar-cg/tn25/commit/6299bdf652634f621cacf528002eed03a0344d48))
* **counter:** explain an empty menu category ([7ca6cba](https://github.com/Prabhakar-cg/tn25/commit/7ca6cba4c43d825641a6343f896c2cf3ad5a1b79))
* **counter:** redesigned cashier screens ([982e68f](https://github.com/Prabhakar-cg/tn25/commit/982e68f1ffd2c643e7335f3ee65d98c5c10ceee6))
* **counter:** tables, kitchen rounds and daily tokens (M3) ([aa514ed](https://github.com/Prabhakar-cg/tn25/commit/aa514ed8538d962f1e7c8367dd24837d655dd60e))
* **counter:** tables, kitchen rounds and daily tokens (M3) ([a705ace](https://github.com/Prabhakar-cg/tn25/commit/a705ace97ac4c92b18f143e1f1079d8878d35951))
* **deploy:** add Raspberry Pi setup script and Windows counter installer ([cfd72f6](https://github.com/Prabhakar-cg/tn25/commit/cfd72f66cbb342d01e444b7c4d1645677d7f8a4f))
* **m1:** menu, setup and counter pairing ([0f4f20c](https://github.com/Prabhakar-cg/tn25/commit/0f4f20ce0fedde5cec156ca0d295b10055afaecd))
* **owner:** redesigned owner pages with a today summary ([c77f34e](https://github.com/Prabhakar-cg/tn25/commit/c77f34e156b16a4a7e361f23977c776015ff7e6b))
* phase 0 foundations (Spec Kit, Django skeleton, installers, CI suite) ([e95bc71](https://github.com/Prabhakar-cg/tn25/commit/e95bc7175f5f4106711ffe29a13074571a02e83d))
* phase 0 foundations and phase 1 counter billing M1 to M3 ([c1f315d](https://github.com/Prabhakar-cg/tn25/commit/c1f315d56e17f081550f729441c945e76bdf1566))
* phase 1 M1, menu, setup and counter pairing ([895c5f1](https://github.com/Prabhakar-cg/tn25/commit/895c5f1b0dc0f8033b54c035dcc8bd3b601d085a))
* phase 1 M2 first bills at the counter, push sync and owner Bills page ([9c76245](https://github.com/Prabhakar-cg/tn25/commit/9c76245f531470404e9b796c9dd125e3cd8afa51))
* **sync:** push bills to the server, safety copies and owner Bills page (T230-T234) ([45d9cd8](https://github.com/Prabhakar-cg/tn25/commit/45d9cd87c408137cc8893ef2d9724e4573deb673))
* ten more South Indian dishes in the demo hotel, with --add-missing ([d8baee5](https://github.com/Prabhakar-cg/tn25/commit/d8baee53cc7b82c617063eed87c559cd1d9e2ab5))


### Bug Fixes

* address CodeRabbit review on phase 0 ([a711cd4](https://github.com/Prabhakar-cg/tn25/commit/a711cd427dcf632ede50033414b51277c5438263))
* audit every print after the first and require the total on Pay ([c10ef32](https://github.com/Prabhakar-cg/tn25/commit/c10ef32be4906dd964c6a41e336ef6ae12c38de3))
* check push replies against the batch and tie Pay to the order on screen ([4b6b64a](https://github.com/Prabhakar-cg/tn25/commit/4b6b64a4a106ba7f74d6cb3bf77866ce5571ace5))
* **counter:** address PR [#11](https://github.com/Prabhakar-cg/tn25/issues/11) review ([3bbe877](https://github.com/Prabhakar-cg/tn25/commit/3bbe877d067b94e07b92fbf0eec6d51a1545f184))
* **counter:** fill the service template in one pass ([cef5d64](https://github.com/Prabhakar-cg/tn25/commit/cef5d64486f6936c3ef7d16f97dc0e7ab59b5385))
* **counter:** keep the applied 0002 migration and add clock fields in 0003 ([0a386da](https://github.com/Prabhakar-cg/tn25/commit/0a386da04e5a2280377e2ad852ed56b7908510a9))
* **counter:** list only files when noting unsigned native modules ([634aed0](https://github.com/Prabhakar-cg/tn25/commit/634aed0813dbdd3e4202d2c59d3c713bb9497e91))
* **counter:** lock down counter.env before writing the secret ([a6e8250](https://github.com/Prabhakar-cg/tn25/commit/a6e82507637bed2ff918985ee2b83f7b528757e9))
* **counter:** make update.ps1's KeepBackups use visible to PSScriptAnalyzer ([24e2213](https://github.com/Prabhakar-cg/tn25/commit/24e22137da578c88342e3793284183b976e37993))
* **counter:** redraw the item buttons when a sync brings menu changes ([536408d](https://github.com/Prabhakar-cg/tn25/commit/536408d88e384f8f6af74fe94f0b7aba8b154681))
* **counter:** rename service stop helper to satisfy PSScriptAnalyzer ([6f1971d](https://github.com/Prabhakar-cg/tn25/commit/6f1971df5497a00ec5bd3d896940323b044e342b))
* **counter:** run on python.org's signed Python ([715a422](https://github.com/Prabhakar-cg/tn25/commit/715a4228a2f619e25fd3dfa3564cb75df8d0618e))
* **counter:** serve admin CSS and JS with WhiteNoise ([775afaf](https://github.com/Prabhakar-cg/tn25/commit/775afaff3e3a84f650567cf61bd3aa239b527b22))
* **counter:** survive a Smart App Control block on first start ([ac91cd0](https://github.com/Prabhakar-cg/tn25/commit/ac91cd0119d8d5387db992518e77242ab437b5ce))
* **counter:** use a singular noun for the Code Integrity helper ([2b5923e](https://github.com/Prabhakar-cg/tn25/commit/2b5923e13bb03fe1af42c441806b84d342aa122a))
* **counter:** Windows counter start under Smart App Control and admin static files ([b8861c0](https://github.com/Prabhakar-cg/tn25/commit/b8861c09bb740a6abed12eccd9e5b2f25e44dc0b))
* **deploy:** check internet with a small PyPI page ([1e69460](https://github.com/Prabhakar-cg/tn25/commit/1e69460bdb2d35d2e90172d2585423a8632fde32))
* **deploy:** check internet with a small PyPI page ([0dcdf92](https://github.com/Prabhakar-cg/tn25/commit/0dcdf9291d684d75b409f27d527d98b7068fb8da))
* **deploy:** compare the saved backup folder as a fixed string ([83ac16e](https://github.com/Prabhakar-cg/tn25/commit/83ac16eee817162967964e87f15729a07dc683b2))
* **deploy:** let the postgres user run the nightly backup script ([3a370e7](https://github.com/Prabhakar-cg/tn25/commit/3a370e70210161878ac7875ec506ab15c417f2b5))
* find the demo hotel by all its demo details before adding dishes ([83522e9](https://github.com/Prabhakar-cg/tn25/commit/83522e951f4a06f9f3ac246c419ff4ea1c62c23c))
* keep the measured clock drift after a restart with a longer uptime ([891f0ce](https://github.com/Prabhakar-cg/tn25/commit/891f0ce752216807a615919313a0624a85e39ffb))
* lock PIN entry in the same statement that counts the fifth failure ([2c5f695](https://github.com/Prabhakar-cg/tn25/commit/2c5f695c4448c98f53acfa8c23cbaa4d42216343))
* log the registry model label for a push to retry ([c1a2a65](https://github.com/Prabhakar-cg/tn25/commit/c1a2a65d5cab11a7e7b33a66e248cda3272c58a0))
* **m1:** address review findings on PR [#8](https://github.com/Prabhakar-cg/tn25/issues/8) ([9e2d976](https://github.com/Prabhakar-cg/tn25/commit/9e2d976d0c6e8bf2004270ad2eee7f3dbaec5dbd))
* mirror negative inclusive GST; tighten the release PR exemption ([063ad66](https://github.com/Prabhakar-cg/tn25/commit/063ad66dacf9ec6e8e0014eee0f4a1728ba839af))
* **owner:** only redirect back to pages on this site after hide ([f336f26](https://github.com/Prabhakar-cg/tn25/commit/f336f26004984c1e7235f639a2b33c4ea97276ea))
* **owner:** return to the fixed list page after hide, never a posted URL ([899004a](https://github.com/Prabhakar-cg/tn25/commit/899004aa899705bd2fca879d916619bbda154954))
* points deferred from the M1 review (T200-T206) ([a712900](https://github.com/Prabhakar-cg/tn25/commit/a7129007dfb9bc1c8218c72c006c256a7bd1ded8))
* points from the PR [#9](https://github.com/Prabhakar-cg/tn25/issues/9) review ([08e3fb2](https://github.com/Prabhakar-cg/tn25/commit/08e3fb2a7ea615139f935230917ff364724e94ff))
* retry passing push failures, lock rows before the newer-copy check, keep the pull cursor moving forward ([6b75309](https://github.com/Prabhakar-cg/tn25/commit/6b75309e98e1e8a3ea4d29359a2974c89fbef70f))
* **sync:** keep database error text in the server log, not in push replies ([f4656db](https://github.com/Prabhakar-cg/tn25/commit/f4656db9ed862ce59dc880ac6cafef51abf7bd6c))
* **sync:** log only parsed ids and a one-line error for unstored push entries ([d487a8e](https://github.com/Prabhakar-cg/tn25/commit/d487a8e41fb59ac6587cacfd518176d3560572ff))
* **sync:** send only a rejection's own reason back to the counter ([4bbb194](https://github.com/Prabhakar-cg/tn25/commit/4bbb19444f0c34d862a7b970455eefcdab476759))
* tell restarts apart by the system boot id in the clock check ([fc3c8f0](https://github.com/Prabhakar-cg/tn25/commit/fc3c8f05c6f3a42a11cce9bb7c9fd2ac69ac9f4a))
* treat a drift saved without a boot id as another boot, test both platforms ([7f95280](https://github.com/Prabhakar-cg/tn25/commit/7f952806723652283b4c702a8a0d4b202fe95d4b))
