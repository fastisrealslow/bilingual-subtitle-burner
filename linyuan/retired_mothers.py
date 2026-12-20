"""One new production job per retired source, without altering the publication ledger."""
import hashlib
from functools import lru_cache
from editorial_policy import source_key

PREFIX = 'ly-recut-'


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()[:24]


@lru_cache(maxsize=40000)
def recut_slug(url):
    if not url:
        return None
    try:
        token = digest(source_key(url))
    except ValueError:
        return None
    return PREFIX + token if token in RECEIPTS else None


def retired_video(vid):
    return bool(vid and digest(str(vid)) in RETIRED)


def comparison(state, slug, source=None, part=None):
    """Ignore only verified private receipts for this source in its own new cut.
    Unknown IDs, mixed batches and identical file hashes keep full protection.
    """
    if not slug or not slug.startswith(PREFIX) or (source is not None and recut_slug(source) != slug):
        return state
    retired = RECEIPTS.get(slug[len(PREFIX):])
    if not retired:
        return state
    def sha(row):
        return (row.get('fingerprints') or {}).get('sha256') or row.get('sha256')
    current = sha(part or {})
    kept = {}
    for name, info in state.get('published', {}).items():
        parts = info.get('parts') or []
        ids = set(info.get('bvids') or [])
        if info.get('bvid'):
            ids.add(info['bvid'])
        ids.update(p.get('bvid') for p in parts if p.get('status') != 'skipped' or p.get('bvid'))
        if ids and all(b and digest(b) in retired for b in ids):
            if current and any(sha(row) == current for row in [info, *parts]):
                return state
            continue
        kept[name] = info
    return dict(state, published=kept)


# Source and receipt digests from the verified pre-2026-10-09 archive.
RECEIPTS = {
    '00b48a4c0073e80de9fb8155': ['f3cd59b23068bcb4b38ac675'],
    '010cd09d6e4f32136011962f': ['a902926269321d8880bb4de5', 'e05bd56e6cb9c313efc6dc2e'],
    '025b23558c171556b4a7fb4e': ['c2cc0c7bf0700a393ca3ff96'],
    '087be856ffd512c3149a49d3': ['4425918b70fbef34466a8acc'],
    '0d9e1230488bc0b39b58a8a5': ['c040a38568740928e32f7a13'],
    '0dfa4a809e013716e502544b': ['36fcaf1ed8e4e1ecfcc47ed0'],
    '18a254358160914e7293e858': ['b072be48e1d1434c03ae1764'],
    '18fa83a7aa2ab0fb33a2d460': ['a7f459455b9bf11d14e8cca2'],
    '207e11a33956c799db50c379': ['7c7c2d583076983f9578ed09', 'd89e26d012edd7d1aae0c925'],
    '20ca735ba79b3bbe0f7bbb5d': ['688c196f599917d1b2efac67'],
    '2164eec687c1e17ae101e43d': ['03fe3864001c61f0e297b99e', '5d11daabba132ddb27ee0d96', 'a7c61c43c4eaec9183e13f0e'],
    '226a34706f07d85b7f72edfd': ['d976f71de485c4f1563af3a9'],
    '24946b4fd9307f3bb7e7cc89': ['87be883ec482bfe0c5749760'],
    '2827ae63b89c2c0333670eb5': ['30414e2666a3c7f40b3ef58b'],
    '37e0608a8f57e7ff2d5877b2': ['867cc19cb3c8c100534a142c'],
    '38913e8cf03a032b4a15c003': ['989be299946629fb87d75fd4'],
    '3bd1394aa99d7e73b7359e9e': ['47728a9b7b2b9e857a6270b3'],
    '3bf46edb2fd82e4dd0a9c439': ['98edc26ddd32ffc848278c77', '9916055c1f638523d8059545'],
    '3d26007e33fd8eca6a5b96ce': ['0044b7d9168a9d2c621e656a', '71d4492c053254d3c7163923', 'a3354f6bc9f7117060dd199e', 'd0d07121d22ff87249ca4098'],
    '3e0164feb3e0781487811975': ['4098d56b08caf6db79b74b0f'],
    '45c8ab9c66c88aec6c2b874f': ['b7ee86c93c3c4a34ecc276a1', 'ea0a1eddc6733d78f2b132a3'],
    '4baf37489d9f30f08615e6f8': ['5ccbff536509febb8d55b2c4', '766f63fadaa4c9929640a781', '78299aaf896190ce4bd7fc2e'],
    '4cb0664637a9e69d77818b56': ['4b992fc9bea156e70cd50bfb'],
    '4d4ca479777b6f4753165547': ['e8317200a316ef1252dad4e8'],
    '4f9e7774a493dbf828e26bd4': ['16ee78470a784d417b2518ba', '6e55ecbe9737a9f5e5c27234'],
    '53369586251ae3bc3ac05808': ['39366500869fbb732657b24b'],
    '55243abec2ef41f1dfc3385f': ['d457fdd860002c1c393cf838'],
    '561b2c84e08b70b66d2dbee2': ['5d1053512eeafc9100df6fae', '8b5d539ef454fe6284419ceb'],
    '59b064d08d63f05c25857b22': ['168c7f3818fe354b6491b402', '4bf3d41bffd749b892f2a74b', '50222d6dda7bf9039fdf628a', '51a706a311ee7b536b3c3752', '59c2e2afcf26b01b6c6e946a', '6fd93f3b5679828a69f537ed', '96cbc6adc24d1a44cc1d0596', 'c3c5b7e871adc999c8e8bfb6', 'caf9f1ab14d36bf03d87624e', 'cbf46f19ff79db03da1725da', 'd969a9600ecb904fee32523b', 'f94c6489ef6f452bd80d024d', 'fe9cdd36af713444c467afdc'],
    '5bcdc1b2d3775053f1513f54': ['8ddfd12860c53cfffc37b26e'],
    '5dd62a68ab0b9669ff30bf85': ['3b62016fb73d53c6c6934e03'],
    '5f3341ec9e5cccbc9c59df0b': ['fca0edc0881f8471121d241e'],
    '662902946aa7a3f701e32cf0': ['09cf121d4f4824b345159f3e'],
    '6962c72a1b4dddd5a0183bab': ['d6a6e0908049a4e91bbe93ac'],
    '6ac83afa64dce0526d230009': ['8b57c7903cbb928bdee34643'],
    '6b7cfe390407ae1d3e4b5bca': ['2f0f685c2e5ad0e93b02492f', '426e15118b95a87f413928d8', '48b45d447c80f39cc2499000'],
    '6d3ce421804dad83854239e4': ['cfedbc65f061f6e0717775da'],
    '6dbf5860fc55093f0ac7edda': ['3cfeaccb04c9233ceb081b82', '6c5993b99a7ef04d4924c04b'],
    '74d3d114700730c58a28cf08': ['57974be0404b17d70ab2501f'],
    '78a5d0966259aad68a1b22fd': ['39690153b5f6e6873fd85839', '4ecc3b0a544a607d07805118', 'd2398ef4c6caefb2d9bcd04b'],
    '7b0674709c77dcb1683bd700': ['f517fd39cbd2a9f1c0807b0b'],
    '7b0dfb403d4f9804840ee87c': ['b6c97b1fc0398e8f285aefa3'],
    '7c54a2f3245c7da78a8d131f': ['661897ea0ee52c11d21735ca', 'e598124373938c57ae0ad764', 'e7a26d01f5e7fb96ede53f73'],
    '7ec2089b77fb855ffc2b5159': ['b50574cf3045f03904d6c562'],
    '8247cb0116a417b8880511a4': ['bd63623689268ae1fc6507bc'],
    '852da24400a10e8043e11d4a': ['748ae1df68409467e12bba15'],
    '876e3a96c6083c926827e36d': ['2771c7e36751964c4e8c5df7'],
    '8bf0fa59ef83c4fd29aa134c': ['529b0ac5baf349230124c39e', '91489a63fb2326f8decf15a1', 'f7a72cb08d0ffbf9f6a19ffd'],
    '8c5ad6f6da7e0a3f76038129': ['93d1b607d5cb328dcab90fad'],
    '8d6a12f30cfdb234381bb982': ['c249c0cf24303e0b6919e44b'],
    '8dd66e915e1e8749ccab16ba': ['6d5b11c47fdfebb0c828c737'],
    '8e511f2714e5ae5d8182c47c': ['f1394970cdbc1d2c2b4d24f7'],
    '912a44ca742ee992fcaaa265': ['78567455514f34dde069f749', 'c577e3d69bfb7109e395d90a', 'ca10407305e5b4f7cead149b'],
    '91921f3232b2196cc36f32c0': ['d32014d4a0657afe8a9e40dd'],
    '9302d1f483225405b3b7f401': ['73eb0a7397d1d1edcc861d66'],
    '95b2313a15afe9859288b230': ['3f1676685c38adafa70f2040', '8f07631a52c4b33eac48387a'],
    '95e420f57a37b80ae6dd4857': ['d5453b826ac5f35dd814c472'],
    '972b30c4deea26ac07d6a1de': ['31f9c15a7f3a5febac8a2606'],
    '984f24528f9c89c2bef31618': ['fb88acf9ccbc6e21ab19b4e9'],
    '9c111e763ba31f5fa741ab1b': ['fdf3aa6635ae96e58996bbff'],
    'a454092ddee71ad3d913552b': ['4d9846c78f5c99fa35c62b9e', '8353c327c937a0ead392c8e2', 'c790706f5c57362c833cfabc'],
    'a47764d9903fad0fc16c49c8': ['6612b58d96327e83fbcf6619'],
    'a486a932c5b9bcac06094196': ['724955291ca55986276a3d87'],
    'a5846436babd470ffa8a6bf7': ['6be6b037032d44276cf9d36a'],
    'a8a4da9d959454c9f75bd9c9': ['ab41a1fba56593dd6042c012'],
    'a9c61fca93b2af6c7eb33a03': ['444db31cdd41bdde5d7ede06'],
    'aabf6b5134fb0ab18e94fcd4': ['719b4b9cd4e0737840b5150d'],
    'af5392a1cbd29e51fe07708b': ['7576ae9519b93dccdfac8c82'],
    'b198e68ccd5892a414d1d9fb': ['4fce6f3625b4a4553a1a9aee'],
    'b218bbfc798834ccd6ff0eee': ['13d3c7e28f9404d2c00ebf48', '2a9e4e130ac1efa8f08ae2c9', '2f44bd82b09d05fdd40c24c9', '34e78df06be97ecdfa89c94e', '3eebb2d3d7bcec05835db441', '42ae7bbb9f7d9b29f89f6e86', '613962f01a0237442ff2e812', '79c2e0423e97f3efcce2ccfc', '89f70a7ff6a6fd9dfe3dc8bf', '9e1b9efcd78caf737125fa5f', 'a8a6aaf667638e3541de0b10', 'b03633b7d8fa219b1fa041fc', 'd10814ebc1af86fd67e53050', 'dd7b8c306b5fd6c9bf89d311', 'f279ef8e75a50e74cba2fe59', 'fa36e284dfda454d6e00f825'],
    'b219e8d61bef213d24ca8c5d': ['b648a47242272e3232b189d9', 'db67bb0ca30276342ada014a'],
    'b2209ec449bcfd7892f64dcf': ['416ca228c186fe5378727410', 'f1ef420c344214cfcc7b6b54'],
    'b599819df5a93e75260ee041': ['22607398077ebb5428fb72fe', 'e233cd360d44fea8289e9f83'],
    'b71a2d61c80fbdc8a960a531': ['ff0e3f172370ff3887743bde'],
    'b784c26a14264f7c7c89c770': ['29ea75a4f8e84a532d3e6fa5', '5f683682d3a31ba1781419b1'],
    'bc08f860e14db6d337952e25': ['0b07929583e88e12a3ed8aab', '907b434dc7dde8dc4663449d'],
    'bc40c09dde2da48419a372b5': ['dc2b0c64d0d71fc38bb8e0b3'],
    'c0e781e174e748256aaa5dca': ['5b0d7ced3ca0be8b2dcd1c35'],
    'c275ae5e89d0321508f3bb85': ['49a6772f32f7be3157e9764d', '7076323d71ad81c6167c6679', 'ea29d1467d2e716d822597fb'],
    'c83c47ba320a9349bb8497be': ['9cf188c5b47c529f9b526bb8'],
    'cd5b7c457bdf18ba244607bb': ['03743b53f1c06691e5b45235'],
    'ce85f79e222bffd5dc7fff2e': ['ddc0158c1f14d12c8eefe287'],
    'cef18df1e509a8bb0710b54d': ['5e2ef331fb904260328ebdae'],
    'cfcc80e07fddd25dbd3c9e74': ['d222a482875a81d1d5ff3bf6'],
    'd103b444ecbfd837ba8595b4': ['a74e974b43d0dba41c1125ce'],
    'd18db4fb1405e202fa0aa8ea': ['84c906eae9570620a4df6e19'],
    'd1da70f0030cb0b01cc8c5f2': ['83e418eb92590f6776c96d17'],
    'd571d5fa6b970c282680bf25': ['26e3ea29525aed36adbdcc3d'],
    'dc4bd29e6cb4da20f3365778': ['1f106f313b50c69d8a810448', '97e5ede388ec13feedb42597'],
    'ddc6809c3d791d1ee81bc41b': ['cb1693cffc52b1f34e07d0d1'],
    'df24130ebeff70a7b5e68cdc': ['af53c585588d619934a3690a'],
    'df24826b80a66482d54e37d8': ['cc1e3326743f06805d56a0b2'],
    'e0095640a591951ff91d167d': ['48869a95907ed2c5a55c96f4'],
    'e76e3e2f600b7bcd5943d840': ['64b40ae4df51e2bc8d923a86', '93d1bf1f529820db8baabfa4', 'c6f429392d7b0463c6f8182b'],
    'e850e5eeb94e2b7716f37c0a': ['ff822dfd8792c03cfb51edc0'],
    'ed04535fd96e16e7bfa96c76': ['09800d7831383f9f033009a2', '6f4d346a4e7943bf0932b80d', '972d65c182e0f79611eced0b', 'b8bf27054106e9cf229a044f', 'f940f3059dfeb11a7a229ac3', 'fca32e6d4df6da83f33d3da3'],
    'ee068f0ded7609e092c9994c': ['991959b98fb6f4325f3167a9'],
    'ef5a8ffda9c80d3b39bc91a7': ['00dea683b0bd0e8935b10e49', '5482b05330e64512850c63ee', '7e949532f7014ecbc3e1abc9', '7ff79f6a4e1c1ba18ed4c1fa', '8fd67d7fedd07479dd5357dd', 'ef8da7b32f84be26803296d1'],
    'efac26d77653a1f3b50402df': ['e468dfd52b9c1987bf2d8c69'],
    'f04112707550b744458683fb': ['6af109ad9b79c026bb969a2f', 'd292f6f95025ab39438822b2'],
    'f2a0767f8ac4eaa2bb1c3ffc': ['eb5a404fb603cafd27e3c1f8'],
    'f35c0d036445b923551e547e': ['52d21e7a3dfdef614efd8a4e'],
    'f5a0a39ddcc664182fc9642e': ['ad07c29842a3f5f8b13ccd27', 'bf317d08de4758040a63fc30'],
    'f731d8f341a26b9654af77bc': ['2c5ac677ae64d1ca76c6bde0'],
    'f7d0613fd0434ab7d56cae90': ['73c6e3b3cc203a4a10e071cc'],
    'f82b4cc4538a0b524bb8f9d0': ['8f35e36348388783bba44e66'],
    'fb5c0ea9c1cba1aedce54817': ['72efbd4769f327b2291c8866'],
    'fb83e4b6875ca6f2a9688f3a': ['282e7fed6d5686c35572ab88', '39f3d1bb5b79a39b57fd1ffb', '792e12a76949c54a25c8ee88', '88f06c245935c0ad12a19fa1', '8befd23dad7e1e6cd9092f09', 'e4960bc7683a190f44f01731'],
}
RETIRED = frozenset(b for ids in RECEIPTS.values() for b in ids)
