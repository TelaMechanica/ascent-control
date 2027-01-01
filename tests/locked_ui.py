# Re-pinned 2026-11-14: explain the confirmed HD Pro build hold; no layout/navigation change.
"""Public UI pins; previous checkpoints are historical anchors."""
from pathlib import Path
import hashlib
ROOT=Path(__file__).resolve().parents[1]/"runtime/www"
LOCKED={'index.html': 'dc7fc3ac9fe95db233793e39633a8c07aa6bd9ef7deccc99e43b6a42ba39a67d', 'app.css': '71507f6930aa28163b20dc162772392878434d5ad77c108730998b187ff205f6', 'app.js': 'fdbac69ce1e9f330bdc256f4fd2116362c6f8adb258be14db4bfd37974f690bc', 'i18n.js': '9354380feb29a789e8544b0ca6140b19f5259ade9cc74a7fcf1abe6286f6ca27', 'assets/ascent_skull.png': 'd79322bd44bc6c22780daf17301018ec3f61eb31b6a0151d1e900ba159161d02', 'domains/rc_source.js': 'f4d3ec37640d131369a37197f5ca28a3110410ba09c27d836a0c84d91e4fda1d', 'domains/widget_catalog.js': 'c9fa9256d53d5da9fc2d0a1dab9af7a318353c27efa6397d52297ba76247c9dd'}
# 2026-12-15: retry busy status reads only and distinguish session failures.
# 2026-12-15: remove the clock row and explain widget status and panel ownership.
# 2026-12-15: gate optional Tracker controls on the active receiver.
# 2026-12-15: gate optional Tracker controls on the active receiver.
# 2026-12-15: confirm Tracker removal and offer Max Ownship installation.
# 2026-12-15: explain missing bundled Ownship service.
# 2026-12-17: receiver profile navigation and verified storage status.
# 2026-12-17: discovery-bound layout Apply and compact healthy widget status.
# 2026-12-17: report an unverified Picker instead of an all-clear after a neighbour operation.
# 2026-12-17: keep NetRunner status compact and move card details to its menu.
# 2026-12-17: confirm a supported Picker size before saving and applying placement.
# 2026-12-30: independent visual widget status, overlay visibility and local simulation controls.
# 2026-12-30: reviewed recovery choices and in-place reload after an unconfirmed save.
# 2026-12-30: distinguish interrupted recovery from first-install discard and a missing renderer.
PREVIOUS_PINS=[('domains/widget_catalog.js', '99f0fb06485e0041a4d2eb3705293a8cb66f14b9c59906248bfa663dc25d544d'), ('app.js', '7af66761b2b28180bb373380e6bd825028aa67282d46e979cb0565ae6be0150b'), ('domains/widget_catalog.js', 'a1579b052310d7bb02f8d6bc13e49ce6829b28d358c9dfa3beae047128980c91'), ('domains/widget_catalog.js', '99d2da20286d0b0e9bf1ada0eb3a6b857f8b5010c6db643412d20dad2e525d2f'), ('domains/widget_catalog.js', 'cccf6074374d518a76591229188d76b2fce21cb09dabf1591f5a1d27da63ce3b'), ('app.js', '74521f519b1934816c39572a55f519f6e5937b7773adba6bfd541602c5cb58df'), ('domains/widget_catalog.js', 'eba3bb25c03b9eaad9966e7ab303a1875ab43b619a484c78cf237c863b299864'), ('app.js', 'f7e5f5cc6e0077d87cdc7f70a8d5a47173ce32abdfb045fa0405a2a1a83c4ebb'), ('app.js', '066a86bdbf6b93570a78a573b2a2330e9e458a9302a903ed99960ae3688566bf'), ('domains/widget_catalog.js', '2d17898dea2ddfb42d9a95d37fde64ee55b95802a41c2313ba1f407db56374a2'), ('app.js', '9de199a458032cf6910946eb751f408e7ff8207e00ce925b686b932d9a4ce630'), ('domains/widget_catalog.js', 'ddc5324db03a5961aab08bffb565612949c6392ea83e23489c4fb919e27aa4b3'), ('app.js', '9de199a458032cf6910946eb751f408e7ff8207e00ce925b686b932d9a4ce630'), ('domains/widget_catalog.js', 'a972ef863ba15f0622e791de02c0bdc080f83c380146f00f6634121b7bd41515'), ('app.js', 'bc53bdbfab819fdf3f281f0576200a366134a586eaeda978d21495a84ea755b4'), ('domains/widget_catalog.js', 'e55745e035a6e8950149e37a9f1f7cb40afa5842a995af6c1915d6208397a176'), ('app.js', '1b3b463b19eba40a47031f428c2cc9a7dd79c3d2ff1d8a18038a5b15a29b55ea'), ('domains/widget_catalog.js', '8aefe265d9d1c081d94cc5f0f9aadc0865571446c14d3ca400bc600ee9b46174'), ('app.js', 'fd31edbd931d8d3f1cbfacdd0e11345f4333573150c4bf8e092734af65e555a7'), ('app.js', '14227f02aa9a9d6cf7996c28b7df2618cde781e98f23f07222aebf0bc75076ec'), ('app.js', '8ae80611b5e445efc6b8663282c17c9f5bd0fd2adeeea2ac244adc05f6f823d6'), ('app.js', '09fe0c7de8f7674afaaa37d08ccf87088be5af5e9a443706cda590eb6cfdc1f3'), ('app.js', '5eff89c78d1f49007e7b9fcf107a7558399c72d2e7aaef5af81fed689bafcf1f'), ('app.js', '23e4ee04b105e0bfffa843178a1f5029860457e13b837c73bf85431f9f21dc47'), ('app.js', 'befe0bf9ae518b50f78380f42ac412a726664266a817d6613ce0a235e793cb4a'), ('app.js', 'c338f99c85d8014a46de9237e75f6f252694d41b83a6b12479fe81ad89861e1d'), ('app.js', '04950a9c0d4e5909160be4f719c2321e1bff1854474668d8a388598640b6c7ab'), ('app.js', 'c542fb4b3d49bb1e46915dfdb62b779d54099725c76aa8efafb3e1229af8bdca'), ('app.js', 'c156a7539b5b52eac96ca4a779f029bcd3eec640431ee0038f1a1eafff05541c'), ('domains/picker_status.js', 'e1b55dc66d4f20508b88ad7434ce15acee7bd362805b8a3c884e36f8ff0204a1'), ('app.js', '98d0d5ab7905113af236714cb015b6097e25ad7589fa121b904327c9493d4ee7'), ('domains/picker_status.js', '635fcf5e5504163e47d9f4b5596478cda3e64ff0309df3ccac9f2b2365eb8a51'), ('app.js', 'a11f9f413c9395cd18042bb651187925e7e3cd669f99ec2e4acf630a2bf8530e'), ('app.js', '292936911b11bccdc40ba8d4cc9522018a5173c988ed3cfb1691760d5d94c5ab'), ('app.js', '2c10a3694c80fd601552d491d97d0a7ef54fceb608417661340f6d95704cd910'), ('domains/picker_status.js', '0fafae046c753b070fbd8b8a424f4a27b7958101bfff7d736825381d22999701'), ('app.js', 'e840f388de351fbd38f3447fc5c7ae8fc13338e619c96a3cd549276ce1007f0c'), ('domains/rc_source.js', '139901b70a622ccf15ffcda86ada6b7e2caab1dbb0d018947777969f00f90895'), ('domains/rc_source.js', '38762643fd7eb917f017bb7dd340c6828c93de87e35b26e0ec42b6eac2df536a'), ('domains/rc_source.js', '55b69cadfe344a46e0a3845d28ca9157e244a3f88af9e6e14bdb63ebf883fa7b'), ('app.js', '6dc6d8f72d48b2f19381fff4d35aedb8267b875abb492e54109298d96c7621df'), ('domains/rc_source.js', 'f5ad4abb9d6e9a18f7ddfc3978db85e69987daddc596393725d62bff749c9bcd'), ('index.html', '03e9b5b25e081e83eff3b3f4320d67a6bc320f93d2b5a78d732df57fa6e94dac'), ('app.css', '4e52e478f094ca052fe708056294bfd37c7079242c4986b1b75bf27b2f71a0d3'), ('app.js', '047e1eeca00f4e3d36255ebce38e42cbc9dc0cb9dbc305bcfb7a85be63a894dd'), ('app.js', 'd83a2057c43361e062bcece2d0924e35263f39d6939928cef1c42a0dea2eb838'), ('app.js', '5b607d28dba901e7970008557f2d29ead83afdb5f047a34ca5c009bd95972283'), ('app.js', '6af7afc37c95fe4459ca764d977fef1de8580ab44064983e8a717e07ab397b0b'), ('app.js', '56f699671270ee2caa3afd3fb3eff01e0740c8eeb7eb6d9c7fc95b3e3ff4d922'), ('app.js', 'a9ffe92c3e5ae814ff4893f009cc0c61cb76c573f211823b77125b45ced408b9'), ('app.js', '6f56c377ac334c7a4c9754046d7566ecec53617f3d6fca99f175533007bc4063'), ('app.js', 'a07cdad2f1567d2c3baf9e4de598fd99eaac8f9b015d1607ea095e37bf7ceb68'), ('app.js', '77bdc29eafdec9be4da8cca6a035bd8a20a7ba55e04b1a9856a3a276e9555229'), ('app.js', '0f1152cda132bc54f76448192bb0491992d292db06f305b3decbe48c54a15f0c'), ('app.js', 'e4881b5dfeedb388035f665c6b091a11281645eaa80e43e80fa7b2b2f474be53'), ('app.js', '2b4cfb0a150abbc9005da65c73799da6022c07392bcbdc285a801ee5c33a98db'), ('app.js', '2e3b0b00f2a5e4b05d5b870cc84d2e10126e4489510eef6b0a1721aef9cc2ae6'), ('app.js', 'f26ee43692f53e4392015c0a27ee539a5ada6d10359036fc64f3df499f582ccd'), ('app.js', '7aadab1bff6d3ee802655cf21fee9757c6650e50159795940c0754d4b53782f6'), ('app.js', 'd2615a6d4e4c6e8c2cb1f379e65d4e76aab34886e0b2cf2785986115adb38d49'), ('app.js', '16d1be555b12d720d21d2a752fbe22e7ea47544a7f6b027cabb0e4e3defdf211'), ('app.js', 'c6e59996cffe18870d81be8e08eb8c48d9c842637f475c3cb1a6e44faa9a9c46'), ('app.js', 'b967c3c63f07b27cc3dbe86f3d0e5ca6818af4359114a9574954cda28c4aba3a'), ('app.js', 'e20ad99f0e4bef17480bf7e14348206d99d41afd5dab238028af7569c2089ae5'), ('app.js', '9eaa486f9a29b4c0429333c05734e47426e82f28db872da31cd80c43a3c75233'), ('app.js', 'f502bfcc372c412f69441e480a0621149198dc1d9b951ef8cac7b8149fdb7391'), ('index.html', 'b55a1398455cbda67a8e04b8dd663c211c7d77e3ea781f099c5e0ba71ebd6fd9'), ('app.css', 'f679954119a759241c2fcf9c76955f13c55f2fb0216490d73f8e562d8b9be386'), ('app.js', 'e1620ec21aa52e3b65c10ddf5888a530224c93981dbdc74acb42e0103831ea94'), ('app.js', '2b9bd9fc4c6e7523e6e7705c2a8f914f0c59cef10c045baf9440c4fc350ba2bf'), ('app.js', '159a7ed82c22e34415b45250957e6e19d375ae4061854f8f954bb4dad6fd3124'), ('app.js', 'e97011c6b847924e2ed66a198030c4058a001f30ac8cd50c260590b71809314d'), ('app.js', '7071921855770e9384d18c37431f3db20a060b55836528fb2f8b92d0bbf44f61'), ('app.js', '0f3963bbcabc6e9197dbfb55d0f4a72537687da2cfbb934feb95ae00c7102597'), ('index.html', 'cf389bb114d9c13f1c1324566d26fb1ef7cae6057bcfde4909d158c72a38cf61'), ('app.css', '87bd3afd7bda6df05be8d8079704555331ff6877d3a9172edd2a162b29ca31fd'), ('app.js', '2a4a34ebfba4702af4a53f7f7e1540457bab895a327c5c227a400778199e5b2d'), ('app.js', '103eab22190b600f7aa214910fe77e0c9e0600a6af9d6395c49ff6aa2639f492'), ('app.js', '8bc18e0b848600c83d26bcc79cf8507ee2c008945372926b8b152f6470a4e7ab'), ('app.js', 'b390aacf3d0340d941e3605bba94afdfb35b47feba34dcc25cddaa8fae7644d5'), ('index.html', 'a28c1a61004d5d8ae22813ea26236c0aa6ab267698d4e19d74e344c419093e13'), ('app.css', 'ebbb114b17ebb97c410c6cc8af81cd330705bd056054cf9ad53e62fca078720f'), ('app.js', '7df3b040aa5d9341ca63ac52fbf143d7e5994dc72a1f5f300608fefda8006c63'), ('app.js', '39a39d81206eaca506cc4443e4af4a03396a7987b06c473860959585b1a98f34'), ('app.js', '32e7d4aef6cc41a51eb28c95734041e38d694d9086c2ba66ced1bd9142774d9a'), ('app.js', '84c72f4fc4ceacc609b7696d0c83c68b7a28bf8d1a9e2608668248285f6a47e3'), ('app.js', '46335af61d76ebd8e57fa9a9779af018a47551904e9d5d292de3d53863d070a8'), ('app.js', 'b26c0e1279b994d9ce13421abd9d651198c8f999b617050eaf5b15a287162035'), ('app.js', '621c46f39da87353fc8ba502d8748821fa8c3327a838355d8a8dfe346f4d444c'), ('app.js', 'c1d4f9e3bd9a9efb8fb53a40b040aa3a4178e6de52a9f245e76e70360aa7ed57'), ('app.js', '944b39c31c2b3ead4badbff9ea64b364fdc2f27bfc500bc8cc4ba3a055270109'), ('app.js', '9275ef7f20f88ed96d9aee0aab0034924a86e4bc94625282a3970be3e71e7c30'), ('app.js', '2715ab39fe7dcd75209ed94d1df32b396d2e540fde58816db54e80ff92d0b95a'), ('app.js', 'b91a26f4922301835b7771440b32b5391746fb0511acdbc97a23ba91381c974e'), ('app.js', '110aca8e55c63dad35c723c36578c8574319fe9f03b0bf7cb0e1728e70ebbf06'), ('app.js', 'c2d3eb66b34c5d11e4ad7956e09bf448596dbdeda9c9b6c8bdcb993e9f016482'), ('app.js', '94ab11f3ed27d74afc1f0f25a5eb73d8dd082d7dbf95119a1d3c9291402a5c2d'), ('app.js', '0246a8e0c485cb6e58c4cb45c23d45ca8ea1cb73f4d0a8aa79aa3640f6ae3bab'), ('app.js', 'fba7bd7ef732c1268e7c4a66e215a5b9ee86252ea3c68bd7ed7087ba89b904a7'), ('app.js', 'ebc236413343fb027d7de7441b940e288e6c3d9e47ce42a5245c77cc27836bae'), ('app.js', 'bb41cac98a6074785ea1a0f11e5bf828164400e88b65ab5774bcbf63a31a28ac'), ('index.html', '3a68573ab204b1815e4f4d18478d870576a95933893dbe89772fffeab583e48a'), ('index.html', 'f2ea10b04d4b10e31b806d92972825b0eba89e3065aa167c1cfd5c567f7c71b4'), ('app.js', '9c25a5e3281a18f5304e9d8b9189d7aeb760d4b31e210fc1e4ec330f1060c5ab'), ('app.js', 'f71ec909c75e3116e015539e29f3a0e737acd82b308b74004e5ad41a3f404d6d'), ('app.js', '4b7ce62b3c96135a3c0a085c76257c8473d649eace9ee14ecd016034b1de3053'), ('app.css', '809a639cc24b555dca5d69877ac2ef5a60ae92384971a3b6b762cec9ab3e7664'), ('app.js', 'f843316bdc05db4599db2271352b1ae20a0ede99346589af6fbdeea46d5fa8a3'), ('app.css', '8b9824475a24a2945cf88ed1ca78efdbb08121b6b36df69ba98adcb50e0f8776'), ('app.js', '373af296fc21c252be61e15d066df262575cea0860f1e9e377ce7c53e7d4160b'), ('app.js', '162b36ec43f6f60b6c27285dfdb9123c563100ae4e9d1bfaf831bbe71f7ea70c'), ('index.html', '21c5bb57dee3cb95012171939e3b239b579aec92b6b381755da69782117a9d43'), ('app.js', '10fd50864e84f83a8450b49b91fa84654eb5bf51d39ebbc218c5e3a6736a2bed'), ('app.js', '0e9de9c8fd77b280e54073ccafbb771cba9b115aae2b12de88a7cc70e7d8a02d'), ('app.js', '9dff304a8bd6a91140962f6e709926ec1f18e8c3002bfcfa76c172171ef16446'), ('index.html', 'fc7547652ac1456534f081a9ca9552074add7efc0623127abca996af81347788'), ('app.css', 'f4efcba67190b7f5b87ffe66392c94905b40522fee8b28f5966a41913ede032f'), ('app.js', '1d823244479cb9d3e605f3e0c3133f72f85086fc0fba5b26d54ac549b4194ede'), ('index.html', 'f8a79aaf812a21d7e7c0b5f27a6a31e136bae4a299301930edc4167b80f55934'), ('app.js', 'df022a414f7d154c2d732050bbedb854a3e26c0923cdf9b0946b306c4c60c84b'), ('app.js', '01f8a05584e44439e015192765c6f160009a31c5f050bcf37a9d508dfe10a1ba'), ('app.js', '73c5db83f1a35906e3451c840c9a3c4abd3ee932918cef26e3662bbe2baf40d9'), ('app.js', '28443ecf0f3589c58cb8983fc33b3096b201b4d24af5ce3fc3a92f61a4a0ca37'), ('index.html', '6027030c291bbd54ce28950409507dab17ebcafec51cde76c8bc18c6a6ed3485'), ('index.html', 'f8a79aaf812a21d7e7c0b5f27a6a31e136bae4a299301930edc4167b80f55934'), ('app.js', '850526b9d16af1ebf18e77134d9d5bd57ecb99e2a5ab0ab6221955a4f2483e15'), ('app.js', 'd34962ddb8492af135bd1d0be6745ca4611346e3a6de782eb13fab0be1d4fd87'), ('app.js', 'bead74c09da23adef4927592a41367476dd5eb4b506fd2dc2341036ba92e0362'), ('app.js', '21ca71538b0aca4492db4bc67a850acce9cf531427f995a768da434753800a16'), ('app.js', '1e13be9c8e7c016f9bf5f17117d473fb35e67334104043e10755c89fa2243ab5'), ('index.html', 'b6612ca3fd555d0b5527870a18699df5f8133505b23bd0595b6431c635b9f95e'), ('app.css', 'f4efcba67190b7f5b87ffe66392c94905b40522fee8b28f5966a41913ede032f'), ('app.js', '003a8178e151d29d4e0433c1fd9daa073999abf53a7669fdfe412fa3f57fa159'), ('index.html', '8f02b5d98f7ce52e492f5aaf7bdbdb3871417734be5ab2d7bc0a206230e2acb1'), ('app.css', 'b4d9d7c096cec46a8983dd53241c8fdb34feda876b40cfebf51c5446f6c3637d'), ('app.js', '1c03f88fa279a5fc18280809a29406fd6ffead2ea3ca1e180efed66d94348a7d'), ('index.html', '676ad485790bfd48208a896ad04f444a9233a8b23f0303411267890621c6a121'), ('app.js', 'ba19f8b86434784c1c5ed2885e2a7a98be0becf67ec926c98e1af60b15340b6c'), ('app.js', 'e3b81b44f67add0e889175dc61a83c934e24bb4f9bc04f8900460c989bdd8a66'), ('app.js', '0536d2eb82a5e072e5a84c7da37c94bd95c340174f33dea4886f90411d3f6c95'), ('app.js', '8893ffde59616ee55c16963224fbbc225ac698a3e60dec016598f3e11f814ec6'), ('index.html', '62d7cefe525bf9a16a1199cf523dfe9444a7b9e3b423cadae888456dd13202cc'), ('app.js', '8b027fbfef8568094d049d2f541955a891fcf0f3cfb1fbe686da9be0d2a1219e'), ('app.js', 'e989da4244ab917f9c80aff3699412f8a0b840968d48d3b765f9f9f5fabb9f51'), ('app.js', '77db09f04fb2e2407494fd3de9b543e09261b6c3ffbe0c49797917599dccf547'), ('app.js', '66141f25dc2e34c618b2616e53cea76c75f19054b1cd7b72b5e5de2a86e57115'), ('app.js', 'b20b4a699cf3a4e58789f174b03bb076ab8c1e608192f65a186b91c36823ddb4'), ('app.js', '7dc73aa36631f499646c6a5b5135d193ec927082f3e01a66a6e689bf92259066'), ('index.html', 'dc7a11112cdb3603803100fc38de947c90cc0634d0b50aaf04027e17cda654c7'), ('app.js', '806d4f149c4c77fd58e15c4e7ad59c7e3c8ef4a180cc8b6161a1acc173793e0d'), ('index.html', 'd394fda5f170301576c17aaa89faca72e2585feaf945ed4d41b64f3af6d79944'), ('app.css', 'f3007db8a525351d47ecc718a03a988105bf834e19e7ad9aa782e65c627f4ea2'), ('index.html', '656e44fd07cf32ba2125cc2c350502ceb33f2fe37fa71e6a7c4f262b1bfb8d9d'), ('app.css', '988d25a62973cabf75d87a31bcc572163fb153eb0fa18c18f420e72abcdcc7f9'), ('app.js', 'd2d3b13900036c5f4185469e943b9150cca672492371f56d924b19d735f247b6'), ('app.js', '329ff86e5430a49a037ee6dc925b0da5e17edccd96cf524f9d402603935db466'), ('app.js', '51adc80e5015252bf494f7398c78ed1d9b806fecd52c7bc6e040da05b5b3bc8a'), ('app.js', 'e28b6a0737a64db9b7c9a9c2aa0347d2cb09a57403f0a8e5f6ba2efd7cf8ee31'), ('app.js', '998d5ba99b88c2eb2e3afc1cd4db4172bfaae81b371e06a590ef3250abdc7e97'), ('app.js', 'de01a1775e067b5dd4ae9cb7c5b366cde6fa87f8580f4a27b13d0cc96a19ce33'), ('app.js', '816557735fca4d27fa82f0d995cce6000911f5c06dcbdbbb3abccdb50d5f28a8'), ('app.js', '2a8f1953ea068e4f5e38d93d72daae9eb194c47842908d11ba14d96cf94c280b'), ('app.js', '1600a506e317de2b23e47fe3c469a1cd28482dff13d98287729418a5f5d9ad2a'), ('app.js', '4c9cb3acf5b1f2f3686a3073f66db5487c858e9e8cbe0c1b08e7ccc6dfe57eb2'), ('app.js', '834ee951fbdb9a4feecce82cbbde090be50c8a1bd848e7517162f55ab02a1999'), ('app.js', 'c018432eb629fb636570c9502374705a9d6a84c02629f69043521fe246b5143b'), ('index.html', '1842efce818c8f4e30c54d813fc9299169884a7b671f21fa25023ffbfbe0e2d3'), ('app.js', '4b7f1e427dc0b8e5903b14d0aca8bd9070e5a4b09c899d017982ab77e4b7e58d'), ('app.css', 'bb4385e7f138d91ac8dea3cd58c931f260f29b7ec7b470a49fe03b7c7734672a'), ('domains/widget_lifecycle.js', '62aac055777c24f5f97b36a53e623f417f590ded1c45a7b36049899cb6cdffba'), ('domains/picker_status.js', '0421dec7b3a4a5acccb8e642a95c262434dcb50daaec49dc06d2af6f2ecccd76'), ('index.html', '0ac3ee0d18b85bec73a378ad10099fed95235acb2f864b81ce7d669501b8050e'), ('app.css', '818bfaad22f893a66a5f3fffcb37b220cc39c683fa61893f44692661a10cd5ad'), ('app.js', '65d0285f5b67b6e19a83ef31cc43b47779172127b10996285978c5b11e625c2c'), ('i18n.js', '9354380feb29a789e8544b0ca6140b19f5259ade9cc74a7fcf1abe6286f6ca27'), ('assets/ascent_skull.png', 'd79322bd44bc6c22780daf17301018ec3f61eb31b6a0151d1e900ba159161d02'), ('domains/rc_source.js', 'b76cd0f67c608f80c87a7759a62e0389641e66b8f7aad59a463aefb4d33043b4'), ('app.js', '90d84cd26c6a0afad1555037b0b881bd75dcd4800cdd91b0078d90dabf9d32b4'), ('domains/widget_catalog.js', '8e73bb75a90f6b3845c623530b3f3c6554561b46a27a233cc914becdfd7e4d26'), ('app.js', '556947ed4058c26936f223f5b26319e4de37a47d681fbcbaf67cb6f308518b12'), ('domains/widget_catalog.js', '9eebd25968ae158565b2523ed77891fd3fb1fd7af516886a0a212bbedbef58bc'), ('app.js', 'ad66e27e771fa01bc5e6c6b645b129292b75f1cc9ce224696cffd34ad7e278c7'), ('domains/widget_catalog.js', 'eeba239728937d4d7f0255de82a589311354c05009f1b2d13cf80fe93d99a3fb'), ('domains/widget_catalog.js', 'c39a4a9b8280438b2ecdbe37d725d8a4927b435087c7790e0f3ae1258853a672')]
def digest(name):return hashlib.sha256((ROOT/name).read_bytes()).hexdigest()
def assert_locked(check):
 for name,want in LOCKED.items():check(digest(name),want,"Public UI differs: "+name)

# Diagnostics lifecycle and host-only background image preparation, 0.43.55.
PREVIOUS_PINS.append(('app.js','4082d8debf322331a31db5ccb9e5a15a6296aea542b4d469e605f54441316f3b'))

PREVIOUS_PINS.append(('app.js','1c07faa2bd69fcd1d35977b63acff6a9e3d814acff748a66cc470b0cc0abadec'))

PREVIOUS_PINS.append(('domains/rc_source.js','b76cd0f67c608f80c87a7759a62e0389641e66b8f7aad59a463aefb4d33043b4'))

# 2026-11-15: operator-authorized Service Mode local preparation in Settings.
# New rendered scope/escaping tests and authenticated HTTP refusal tests accompany
# this intentional extension. No primary navigation, CSS or receiver operation changes.
PREVIOUS_PINS.append(('app.js','eae2ca88ba2e6b694949d2b9ffbe797baa67102518f3de41ba1ad4ab4a198f72'))

# Receiver fingerprint/readiness Settings extension with scoped HTTP/render tests.
PREVIOUS_PINS.append(('app.js','79b0a64bcd8b60dd141f41a60a535672834f1994a210837d2c5151a922178a77'))

# 2026-11-17: operator-approved local catalog workflow and normal Widget Manager.
# Text-only DOM, scoped host routes, navigation and late-result tests accompany it.
PREVIOUS_PINS.append(('index.html', '1c2cfc6d24ca6d8f5aa0a00334a3004f1df18a6416d7bc17a2a692da19072df2'))
PREVIOUS_PINS.append(('app.js', '5a8f9a4d0a281f427b95952425bfbd2164cddb35adaa2090451849a5e7b2e351'))

# 2026-11-18: receiver client-key compatibility in Settings; Widget Manager retained.
PREVIOUS_PINS.append(('app.js', '387490b1edb933e56227d9f65326bd42c399bc95727bbb2e5c8530e115299456'))

PREVIOUS_PINS.append(('app.js', '85d15b081e9a6d5714e7860d754d87c571578f77dd40ca7bef2ff231355d0c83'))

# 2026-11-27: honest Service Mode activation reporting. The failure panel now reads
# modification_state (modified / unknown / untouched) instead of a boolean, so it no
# longer tells the operator "the key was installed, retry is safe" when the outcome is
# only unknown. Backend-driven text in the existing .notice.warn; no CSS, navigation,
# markup or receiver-operation change. Required by the codex review of receiver-change
# reporting (finding 3).
PREVIOUS_PINS.append(('app.js', 'a85d051e6be779b16894e6b21f8c78fbc610e290ea909c612f56602c3b9793eb'))

# 2026-11-27 (refinement): only an explicit 'untouched' now renders "not modified";
# an absent/unrecognised modification_state renders uncertainty copy instead of
# asserting the receiver was unchanged, and the ambiguous message no longer claims a
# privileged session was reached. Failure-panel text only. (codex round-3 finding 2.)
PREVIOUS_PINS.append(('app.js', 'ac2672d2238b525e893b89dae4e11f66e11001afa9a5b375663aecf2ed5e0f8c'))
PREVIOUS_PINS.append(('index.html', '10ed51af4a5e2d687acbe6fc1b6c8780f17a42a4e6ccf8a8ee7e0841823e4f5f'))
PREVIOUS_PINS.append(('app.js', '2c97ab396550320d8d91abc700f4918751d0c6967b351973568c26192f402674'))
PREVIOUS_PINS.append(('app.js', 'f9309ae334f41e5dfea3d3df2d90da7630b2af3f7b712a06c851801f0ff006cc'))
# 2026-11-29: Service Mode success/failure status is now colour-coded — "Set up and
# verified" / "Already set up (verified)" render green (val 'good'), "Did not complete"
# red (val 'bad'), matching the app's convention that a success reads green. app.js only.
PREVIOUS_PINS.append(('app.js', '59e666b1a303cb7d6219b611d36a5f3f66d953f560da0f610201ce8ddc0e9d1e'))
# 2026-11-29: refresh the stale index.html pin to its as-committed digest (owner-authorized
# pre-existing-pin refresh). Commit 891cc0b intentionally changed index.html (MAX reconnect +
# VRX-only Widget Layout) without updating this pin; no new UI change here.
PREVIOUS_PINS.append(('index.html', 'eb42efa6bec92852f37331f3de962125743c16ca67c17389e95ac0a2783a144d'))
# 2026-11-29: Settings -> Advanced gains a SERVICE MODE KEY control (Portable Access Key
# default vs Windows-protected). app.js only; reuses .setting-row/.segmented, no CSS change.
# Pin is the merge of this change with the concurrent typography update.
PREVIOUS_PINS.append(('app.js', '729345e369001dc670f2555c8dc65439b4e567efbcbee7148aac684fd854238f'))

# 2026-11-29: port Codex's Service Mode enrollment status (loadServiceEnrollment + the
# Enrollment ACTIVE/INACTIVE row + read-only /api/service-mode/local/status?view=enrollment
# handler) from the private AC+ branch onto the shared main baseline, alongside portable keys.
PREVIOUS_PINS.append(('app.js', '553b7304a3e8eea12dc2f79f092c61c948efb4b59293678f162e511245f33c1a'))

# Widget Manager actions require the current receiver boot.
PREVIOUS_PINS.append(('domains/widget_catalog.js', 'b7de97c2be044ff5edb530100f698cfcad6ce94dab75ff4d335ed3eee372178a'))

# Receiver lifecycle actions come from the current boot's host contract.
PREVIOUS_PINS.append(('domains/widget_catalog.js', '686c244f8c8c9890f31aeab5e1e613e9197a17a42a3be815dc8b6a94bd98b588'))

# Direct import action for import-only widget rows.
PREVIOUS_PINS.append(('domains/widget_catalog.js', '69dd114ee7763f5790088b77128a2b8adcfd9f5f636c4ad9874bebd15103cc0a'))

# Distinguish Tracker desktop operation from receiver lifecycle.
PREVIOUS_PINS.append(('domains/widget_catalog.js', '6f2ee3d010bd90c24406863dcdc930c9a0be2d3f5fa30cd00a221381f3957bfd'))

# Tracker opens inside the Widgets section.
PREVIOUS_PINS.append(('domains/widget_catalog.js', '2aa97b6fb833f904fd97ca3e411617ba5adb0f54297f56f1aa7e9ad3107b24f2'))

PREVIOUS_PINS.append(('domains/widget_catalog.js', '433f806ce03ec48d1a51613d62bbfaa35691c5b9d7effcfa4ebe04a725368d70'))

PREVIOUS_PINS.append(('app.js', '2406b440fe05e202dadbaa49fa93987f17e3c8b3668dbafeca6d3390670d6e04'))

# The manual credential picker follows the current receiver's key preference.
PREVIOUS_PINS.append(('app.js', '1b3a9b77a5fef02f0c29292d01956aabeff8d03bbd3062469822a8113470ad6e'))

PREVIOUS_PINS.append(('app.js', 'b3ffd17c69079d5f9f32e2e6f8f312c32086a73a59d7d30adcc2577fcd56c4d8'))

PREVIOUS_PINS.append(('domains/widget_catalog.js', '671dc11744d3d14487c0f9b3b991f1a4b7260b5d5e3a054db829396edd1b44b0'))

# Restore uppercase widget navigation and page headings from the recovered desktop.
PREVIOUS_PINS.append(('app.js', '0e2d376b31b73df7099c32fec72a06034a99f714caf062e6bbf594808dc20717'))

# Device Info transport and service tables are Advanced diagnostics.
PREVIOUS_PINS.append(('app.js', 'b91d6b858259ff0d5e12502f0e32640e671eeb420f4b5472192a7e4ba594aa47'))

# Display observation-only regional status.
PREVIOUS_PINS.append(('app.js', '2e763996c8b4c0921a4a55b400e9548cb0d860cb1de0fb8fa02b1ccd25b196f9'))

# Manual shared USB receiver recovery confirmations and selection guard.
PREVIOUS_PINS.append(('app.js', 'b2bfd5ede4812f2ff205f923a460e3d6a59e6662f5f29425aef2d51f783f56ce'))

# Tracker Home and exact package selection.
PREVIOUS_PINS.append(('app.js', '3140ed932a0090da8ed88b18f73ac22e92722cb7bf9d5f7a78f66bd7bb88ad37'))

# Tracker Home and exact package selection.
PREVIOUS_PINS.append(('domains/widget_catalog.js', '40d79d0b0be6f2426b848009cda27ad433b0793c552af4d89298bed2ae5110ec'))

# Two manager tables and sidebar-only desktop navigation.
PREVIOUS_PINS.append(('app.js', '2eefd482c4b111aad2be595019c8a4ea9da12de08e4331072770437f31ae7f16'))
PREVIOUS_PINS.append(('domains/widget_catalog.js', 'dc4a266eaa131890242cc0aaeecb6da763c95f812579b2add20daad3edc517a5'))

# Distinguish offline widget access and unverified VRX status.
PREVIOUS_PINS.append(('app.js', 'a691ab78a3e6cbba6bb335c7aabdde61c60827f63c666e7651ab944d414a4a67'))
PREVIOUS_PINS.append(('domains/widget_catalog.js', 'd23433230a3337570bd6a80b81375bfa5510e4c0fe4470c88ad97fe65170ae83'))

# Separate imported widget releases from offline and live receiver state.
PREVIOUS_PINS.append(('domains/widget_catalog.js', '3c70088da0707ac292047395fea125eab0051031e554ac37e8829acabb93d691'))
PREVIOUS_PINS.append(('app.js', 'cf8b6aa39dcf09a6358ef5358c56760728e43dc4d5e7066aff6c041ed9a4f3b2'))

# Group identical widget archives and distinguish conflicting builds.
PREVIOUS_PINS.append(('domains/widget_catalog.js', '78625b6fd218c3abcd5c30221912496bf9d07e7c1d681bfd76829bf9638e3545'))

# Display verified Mapster release and runtime separately.
PREVIOUS_PINS.append(('domains/widget_catalog.js', '0910df1bab5bf27e34255add7e2b5fc76090cda3cc22929a3be66f3ce9779f72'))

# Select reviewed widget pages by capability, receiver generation and boot.
PREVIOUS_PINS.append(('domains/widget_catalog.js', '02b923d5929d5753eecd00343e96a0f1b40c407bd90c4448523070e10c9cd38a'))
PREVIOUS_PINS.append(('app.js', 'e3025ea2e2919ac9ff42d9f185f7d0356c805463f47749d5cde2ec3f683d3b6d'))

# Display Tracker observations and restrict variant controls to Advanced.
PREVIOUS_PINS.append(('app.js', '97737accc3e9bd396f60083d38d847f0f9329623b5a98e4e33eef3fd822dea5e'))
PREVIOUS_PINS.append(('domains/widget_catalog.js', '3b0051ab44316204796098066f8749cc045273508254d6372f49395c585d53ec'))

# Offer a boot-bound resume action for interrupted NetRunner updates.
PREVIOUS_PINS.append(('domains/widget_catalog.js', 'a2cfa988f1a74fc1708c736c50d332a7e0b57e8f4344bcbb399cf6c13e85c127'))

# Show when the receiver still holds Picker libraries.
PREVIOUS_PINS.append(('domains/widget_catalog.js', 'f94c0c0846351e18ccb59489298b37343a3067fe415b5d90be67ec4a11444279'))

# Show receiver-reported microSD prerequisites for Wi-Fi.
PREVIOUS_PINS.append(('domains/widget_catalog.js', '52cf7d590f418952f88bad001f56ee858a5bf2e8e066792af1d38e8751691de6'))

# Identify the reviewed Picker package for receivers without stat.
PREVIOUS_PINS.append(('domains/widget_catalog.js', '3f732e0be04289f4984bed1bf83587dbc2febbd45de9bc4bd7db1bf9c7c5becd'))

# Report a busy or interrupted Picker operation in Widget Manager.
PREVIOUS_PINS.append(('domains/widget_catalog.js', 'cbdbfa80f3829adc496f5d609d5bc909b2dea5a4283bec10a3aa860a24b18475'))

# Expose verified Mapster engine operations only for the matching package.
PREVIOUS_PINS.append(('domains/widget_catalog.js', '64a84f41a9f604117161053bd0ea443b8ba0052e21121aae1a483ceb8d0a6c18'))

# Show package incompatibility and bind upgrades to the imported revision and receiver.
PREVIOUS_PINS.append(('domains/widget_catalog.js', '75429be81da4d18eca9c1312ca9c45e3c3314cc3ee4b0ae3768b6b070694fb0e'))

# Verify Tracker recovery availability before offering receiver actions.
PREVIOUS_PINS.append(('domains/widget_catalog.js', '805b652ca97686c8a6507b966f52121ce72050fbed620ad672a26f8d11324518'))

# Bind the NetRunner sidebar to the verified package and paired receiver.
PREVIOUS_PINS.append(('app.js', 'ac9c84cdb98d9f70c09d1224ac079288d521b90f153ee5c73f813150d692ab51'))

# Offer recovery for interrupted Tracker operations after fresh verification.
PREVIOUS_PINS.append(('domains/widget_catalog.js', 'e42fb42401e49117b10f799b23937be0532199f4c87b413b401af068e6b43c88'))

# Shared panel settings and independent widget forms.
PREVIOUS_PINS.append(('index.html', 'd13a63f5bee259be56a8a2ee634d30438612492eb703b124d87e279172611bfc'))
PREVIOUS_PINS.append(('app.css', 'd67baecf420e06af883d416212fa6453b2d2746f78e93d8b1af2b5a7de293aaf'))
PREVIOUS_PINS.append(('app.js', '6962eae7ab855beee719059ba50dd50b391e62e1d7ca0340b4d2abbd577e1852'))
PREVIOUS_PINS.append(('domains/widget_catalog.js', '60535d8919e5f36bac259abbe6f5743316c6732d57630d5bd7eae5d8e11f47d2'))

PREVIOUS_PINS.append(('domains/widget_catalog.js', 'a27678ab9f95b5d1315bd3664ea9c9a12116f82bfd818b8f2f84f398ec98088c'))

PREVIOUS_PINS.append(('app.js', 'b49264ca3e5cca3e4bfc2e7ff06b01b16152cdcaec3d310015d8aef38823fe72'))

PREVIOUS_PINS.append(('domains/widget_catalog.js', 'df161a5836f627a9ab6a70946c80e470677fa31249431cc7cefe26a663d5940a'))

PREVIOUS_PINS.append(('domains/widget_catalog.js', 'b0d526452ef4f5b2e5ca6917c0dda6067326dee4d113c58a7b0c7e5bbd7fbe96'))

PREVIOUS_PINS.append(('app.js', 'e02a7d0d64f6cd9c22e60b4d8a4ce4085359d98ba930a74006a6db8b7484b62a'))

PREVIOUS_PINS.append(('app.js', 'cbfaaaa3ebc177ed45acb2b0ade19fdcd0bb667561d29b5aa280b4fe962909ae'))

# Receiver clock status and boot-bound Mapster and Picker layout controls.
PREVIOUS_PINS.append(('app.js', '91ef5d3509ba2e523a6429893f578298cdd01f08f0588ee5e16e20c406bf2def'))

# Keep Ownship in AC+ Application Settings.
PREVIOUS_PINS.append(('app.js', '9e3a4a534dafce8562ae1a5c2726c99d99e898b6a024290bff60c6833e7243be'))

# Add explicit Ownship startup inspection and rollback controls.
PREVIOUS_PINS.append(('app.js', '7e66973803703e5602ba0be3f3076b6da65bad8e95649cd92513f9bf6a9ff02c'))

# Match the Mapster sidebar to the receiver release.
PREVIOUS_PINS.append(('app.js', 'b7684d3aac2de9bfdaa93ed4edd38683955e2188ec13b9abd2c79738894bd015'))

PREVIOUS_PINS.append(('app.js','e5ae6e752adbf3979c47a51bd096a4287a55d22d4927a74656c21dbbe58cfa8d'))

PREVIOUS_PINS.append(('domains/widget_catalog.js','1f73c6c5cc46e115850ddb1e388ad1a79daadfa9e557dae557cadde3a8c6b933'))

PREVIOUS_PINS.append(('domains/widget_catalog.js','2a4b52dfa8cc722e03f1a0043a46d138b2a484ca8e76f6da74bd2c5ad7bf1571'))

PREVIOUS_PINS.append(('domains/widget_catalog.js','60a83638a168926b38228e99c765990de6a358401f758eaf75f0928ea4b78a91'))

PREVIOUS_PINS.append(('app.js','a48909578d9a10a54757609c90b3e7c8dafca0ef379018fa463df83c56ec63ff'))

PREVIOUS_PINS.append(('domains/widget_catalog.js','9357dc40ff089a87dbc9bf63cc12e5a338f36e31f174c7e3a0ccf687ebe18640'))

PREVIOUS_PINS.append(('domains/widget_catalog.js', '0d5f037694c0d02ca6fe8bfea2285cfec386cd0e6ea418f1ab6291513ad1fdea'))

PREVIOUS_PINS.append(('domains/widget_catalog.js', '43dcf4d247193e026adbbad19ede56d912f150378fe1d1a77347115668ad74a5'))
PREVIOUS_PINS.append(('domains/widget_catalog.js', '5d21a5b447f47233a58d599954bd7340f203ffa406e531e40861bacd7619789c'))

PREVIOUS_PINS.append(('domains/widget_catalog.js', '13f2cab9a317a4d2ff346988d718b9dae76684c73f789cb2bcc4612d1b2ee3a7'))

PREVIOUS_PINS.append(('domains/widget_catalog.js', 'c53f0a5ef15568cb3c3ebcd1e84eae8cbaad6326dd952f02992215b2aab66139'))
PREVIOUS_PINS.append(('domains/widget_catalog.js', 'faa97a556038579d5165e024f7fcd1d6e8ca586c98a16423d5d70a7bba2d58ed'))
PREVIOUS_PINS.append(('domains/widget_catalog.js', '91feab1b1d895430fcee893c4ca58d433dc8706dd6e48981c2143d73081cf581'))
PREVIOUS_PINS.append(('domains/widget_catalog.js', 'f51a8e14ea396b91033f48f7c288c823750e005351be263b08b7c0fb7b1badfb'))
PREVIOUS_PINS.append(('app.js', '033eb97873e5eccd100a1127e55adb39e7aceb7252c71375b825cb1b150280f2'))

PREVIOUS_PINS.append(('app.css', 'd3e801c8c85ee690bcd472ed78d219110b43a8fd9c4542554c493ae9cfab2b91'))

PREVIOUS_PINS.append(('app.js', 'bfdec2a4a3d62b1a6511fe94949b6e52ba75ddef2b4fe06b9db3edefb424dfeb'))

PREVIOUS_PINS.append(('app.js', '11b079621e4653e8e824f5712760b376f4bf07a6d997435fdc0647ee69621ec7'))

PREVIOUS_PINS.append(('app.js', '655f483f9466cf04a9725c893449dff6e8c774de88c1b76303ebfc529d6d9d82'))

PREVIOUS_PINS.append(('domains/widget_catalog.js', 'a2bce2ef49e4b5bdeac8ea73d813203020719c45c0848760ee09c1ff560affb7'))

# 2026-12-14: Service Mode panel hides the ACTIVATE button on an already-VERIFIED
# receiver (shows a verified note instead; DISABLE and Advanced re-verify remain).
# app.js only; no index.html/app.css change, no new CSS/markup, no navigation change.
PREVIOUS_PINS.append(('app.js', 'a8e7f038c73d01c055c3de7ca3578ebe9f274efd60e94ae0bd5ea9f89cc29b1e'))

# 2026-12-14 Portable restore in Advanced Settings.
PREVIOUS_PINS.append(('app.js', '132026c90eca8d91381f741b3b67f05fe5ebb6c05375ce90e4e4db63d8de6913'))

# 2026-12-14 Invalidate panel receipts when the serial owner changes.
PREVIOUS_PINS.append(('app.js', 'c3bd5013d24a7672def76acb5dc2364b04b6c3513bcb5ee64ac015d9ae3ac30f'))

# 2026-12-14 Explicit C01 flash and persistent options instructions.
PREVIOUS_PINS.append(('app.js', '588da0af59db6d7d9273720be931a03c36d245e4aa13b3ef538b532b9dbeb436'))

# 2026-12-14 Explain NetRunner radio and card readiness in Widget Status.
PREVIOUS_PINS.append(('domains/widget_catalog.js', 'eef6e247554d0df4d23f241f51caff0e7ac73388e0c8fc705997421df35d775f'))

# 2026-12-15 Verify widget action readback against the initiating receiver selection.
PREVIOUS_PINS.append(('domains/widget_catalog.js', 'ffe9c8d9f14a526d05ae414d5ec2283c286adbcabe1f954283d67e5296270f65'))

# 2026-12-15 Keep the verified Tracker unload visible alongside a panel startup warning.
PREVIOUS_PINS.append(('domains/widget_catalog.js', 'e463a901b1fdcbad271375287eafe4190233fafe737d558fd9f3e2af582b65ce'))

# 2026-12-15 Show approved independent display files after C01 inspection.
PREVIOUS_PINS.append(('app.js', '94abcc2e874a5d13a1642e1d62c78cbc20960a53297a5858dc5dfd8ac3d8ab87'))

# 2026-12-15: distinguish Tracker recovery requirements and display handback.
PREVIOUS_PINS.append(('domains/widget_catalog.js', 'f282bd831c438137fe05ef8e9dbdf63c1636778d3e42852afbaeca213cbba5d1'))

# 2026-12-15: offer signed package review with independent publisher verification.
PREVIOUS_PINS.append(('app.js', '97fbcd610aad5fae68c19ba44759aacadd60889e8fc13f1d4d471da08cc7279c'))

# 2026-12-15: offer signed package review with independent publisher verification.
PREVIOUS_PINS.append(('domains/widget_catalog.js', 'f1bd1dfe36bd0d39bd80993b4dc36df5970e590d9382d55594dd6abde45e024f'))

# 2026-12-15: review signed provider and receiver component identities together.
PREVIOUS_PINS.append(('domains/widget_catalog.js', '2d063b398be68f9900fb65d78c8e74597739262c253cf3d5d176ede9ba96e3f6'))

# 2026-12-15 Automatically import verified Downloads packages.
PREVIOUS_PINS.append(('app.js', 'c666462f25f9917cc60457caa1ccf931713fd0f898ebc576e34086d550a951d3'))

# 2026-12-15 Automatically import verified Downloads packages.
PREVIOUS_PINS.append(('domains/widget_catalog.js', '6c37cb2e32bedf79c9a4ec55bcc51039470d85cd995b892572d89ec12931485a'))

# 2026-12-15 Show USB identity timeout and automatic retry.
PREVIOUS_PINS.append(('app.js', '66b6a5f8b81a6c1b3b8beb6fb2a37e3d3c4f0a50ee87c1569c96c083f75a30dc'))

# 2026-12-15 Restore aircraft enrollment in Manage Fleet.
PREVIOUS_PINS.append(('app.js', 'f280f2733095d9c32736558be9112fac466db01d910dba2315a4f87601dbaac9'))

# 2026-12-15 Filter receiver rows and identify failed widget operations.
PREVIOUS_PINS.append(('app.js', 'f77ec47a6dac6b1d87880707890de058133ad79b42cf32c9b3c9b134d6580737'))

# 2026-12-15 Filter receiver rows and identify failed widget operations.
PREVIOUS_PINS.append(('domains/widget_catalog.js', '2509db8254ecec9f61318db963fc6f0dede15b8d43dd9caed61f572c82d21b92'))

# 2026-12-15 Distinguish idle Mapster, missing map and display fallback.
PREVIOUS_PINS.append(('domains/widget_catalog.js', '31a71769799bcb8f085ef5304bcc82485d6954013444f88fa3f1f294ebc75c53'))

# 2026-12-17 Add specific Picker-classic upgrade reasons (step/load/layout) to the catalog error map.
PREVIOUS_PINS.append(('domains/widget_catalog.js', '77f2527e607c3e08bd22e2537fd6cbfa50f048c4d30e5f53d5cb403258ff1e7e'))

# 2026-12-17: confirm selected draft geometry and explain Picker visibility.
PREVIOUS_PINS.append(('app.js','2cfce2ea04dab1f16c829256e427da60da41284b91153945a5ac99c8986502d7'))

# December 17 · Handle an identical NetRunner card upgrade and verify Picker startup.
PREVIOUS_PINS.append(('app.js','37287003ead61c71326cf32ce69bff93f7adc516f6629f05d96517dadcb0ff4d'))

# December 17 · Handle an identical NetRunner card upgrade and verify Picker startup.
PREVIOUS_PINS.append(('domains/widget_catalog.js','4d1edfc2f85ff0b729a6f4c6968b279acd77b258ce114ea578c4da178c15dd1c'))

# December 17 · Distinguish Ground link from CGC and restore Sky LED options.
PREVIOUS_PINS.append(('app.js','221f61fc263fac6c1c4e2f4a03f6fbf9886b0df410d407a651f3b7050932cd73'))

# December 17 · Hide Manage RF on first-generation Ascent VRX.
PREVIOUS_PINS.append(('app.js','2e86bdde5b64680e5746a59000e4651e08bc70d236cbedd34014b1fc32129072'))

# December 17 · Ascent VRX Ownship settings.
PREVIOUS_PINS.append(('app.js','0326682a3cff5854937bd3a9b5f652e35e654f4883e317a14578977699249f2b'))

# December 17 · Ascent VRX wallpaper staging.
PREVIOUS_PINS.append(('app.js','2ed2ec0d36c289b8fc98e61c8a3c562de2e109682ee0997390439cc41b04f6ec'))

# Max panel sprite selection follows Advanced. Keep status refresh available.
PREVIOUS_PINS.append(('app.js','dafeceb51db90c5b535a620e4aa845c7abab9844357cd4e6aadadb3fa81546c9'))

# Preserve the prior panel transfer status checkpoint.
PREVIOUS_PINS.append(('app.js','a3f1c1760cfa722c9b013f8b6a4b65b14357f9fea2e3d748fbaf126b7598a7f3'))

# December 24. Retain prior checks and the c2a7b1d manifest before EdgeTX Live setup.
PREVIOUS_PINS.append(('app.css', 'c963c92ec58d81c56d08533fb9433febdf30dbd51c0b3a30360540a207e19d3c'))
PREVIOUS_PINS.append(('domains/widget_catalog.js', 'ee718afd408ba84cabecc57b984ed78fd580e2bf111ce2c4f6f528cbab636614'))
PREVIOUS_PINS.append(('app.js', '4c8a1512c79aaa0efe9b5f7281e41bbf6fcfa0b13ec5afaa7ca4b70418498103'))
PREVIOUS_PINS.append(('app.js', '2fcef3309026e972aad30195bfcadc0875264c493159a97a1ef6ad9b69c3237c'))
PREVIOUS_PINS.append(('domains/rc_source.js', 'e8750a0fffa654a0fb74584df8d796a87ed5a43dbebd92affa812ae839473e65'))

# December 24. Preserve b844d74 before the dynamic monitor and Advanced CGC controls.
PREVIOUS_PINS.append(('app.js', 'f2939cd0cd041e87f7cf1d69f0ff31a05acef1dac968d35cf40b2d6d77f01f19'))
PREVIOUS_PINS.append(('app.css', '3eaa8a0f8b495a9e359f231a2c3754e0d83f6e428b7b766566ab73655ea70bad'))
PREVIOUS_PINS.append(('domains/rc_source.js', '4eb621ece77b9c02b882824628a669dd35db4635a9e72a3d2d718f9023d67977'))

# December 24. Preserve 9a94de4 before Live and Settings night preview controls.
PREVIOUS_PINS.append(('app.js', 'a2ebf24fc5f734eead2ac4b7b368733345797b253f097ec454d4e98e4672ff5a'))

# December 24. Preserve f59e789 before local firmware compatibility reports.
PREVIOUS_PINS.append(('app.js', 'db567f5a391bec3b8e07d60322320157c92551e7d9572c93814fc1fa08715637'))

# December 24. Preserve c510d57 before explicit AC+ zoom pairs.
PREVIOUS_PINS.append(('app.js', 'a9802ba0726c69227ec82eaf1186a42b3bbcacb5347362bee8c83d7ed837928b'))

# December 24. Preserve eff9eb0 before paired camera profiles.
PREVIOUS_PINS.append(('app.js', 'c4ce25a73ef8dbc781ec05de918665e68356089769233bb8b4303ca60204f47b'))

# 0.51.43 shared MAX review and serial restoration diagnostic.
PREVIOUS_PINS.append(('app.js', '90d84cd26c6a0afad1555037b0b881bd75dcd4800cdd91b0078d90dabf9d32b4'))
PREVIOUS_PINS.append(('domains/widget_catalog.js', '8e73bb75a90f6b3845c623530b3f3c6554561b46a27a233cc914becdfd7e4d26'))

# 0.51.44 MAX repair, restart and rollback controls.
PREVIOUS_PINS.append(('app.js', 'df86b9397300c454f096b05163a0f9b7d7a06cb1b38e68ca88f21addcdcd73aa'))
PREVIOUS_PINS.append(('domains/widget_catalog.js', 'feb9047e2a261020fb078a18d9a406bdbb57b0d86489c4416b6ac29e666ce846'))
PREVIOUS_PINS.append(('app.css', '71643897b511fa06268ff77acb838d3c17d13d577d5e863dc3a8756762acc551'))
PREVIOUS_PINS.append(('domains/widget_catalog.js', '269325da5d768c2fbdab8c84b1ae6e61fa609f787811cddac3c037471ab541a0'))
PREVIOUS_PINS.append(('domains/widget_catalog.js', '98a9b9c5bb97d037da78fa91c495443c9618fcc2d591723f2043bac32c0a2821'))
# Preserve the settings panel before the reviewed receiver switch.
PREVIOUS_PINS.append(('app.js', 'bbc5c227b5e35557c86d73a31b9301de426786c2f8d48da619085a9b96689407'))

# Preserve the switch controls before launch-bound input settings.
PREVIOUS_PINS.append(('app.js', '96e9c81f4e8790a1e243102456666ba9f45fec99d192ace2ec8c67056a2cceb9'))

# Preserve both reviewed parents of the combined controls and C01 setup.
PREVIOUS_PINS.append(('app.js', '3f464a4d16128d5070722cfb57519befc844337d335d4e77e50d61d6023b092c'))
PREVIOUS_PINS.append(('app.js', '95f0a511ce4a1ffcf21168d050b9898cdc6dcf3b2062f90925373d2da185eb95'))

# Preserve the combined SDK and current library import builds.
PREVIOUS_PINS.append(('app.js', '91a410fc026f6a01bac5e07bcafa339a1ca028cb690ac0dde3230a4ea0321ed2'))
PREVIOUS_PINS.append(('app.js', '2aad049d95612f869769afe86b5dc91f82eba407c490e2519421697fcc804233'))

PREVIOUS_PINS.append(('app.css', '71643897b511fa06268ff77acb838d3c17d13d577d5e863dc3a8756762acc551'))

PREVIOUS_PINS.append(('app.js', '847da4100b7b3c60b4c558477fcc78b1cdec1d551dfb5f265ab38125142085ef'))

PREVIOUS_PINS.append(('domains/widget_catalog.js', '327f810eeb94178f1586ff6eefb34bf4beb41c095cdd7861892f5c82b54abe5b'))
