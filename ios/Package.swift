// swift-tools-version: 5.9
import PackageDescription

let package = Package(
    name: "BMAHSCore",
    platforms: [
        .iOS(.v16),
        .macOS(.v13),
    ],
    products: [
        .library(name: "BMAHSCore", targets: ["BMAHSCore"]),
    ],
    targets: [
        .target(
            name: "BMAHSCore",
            path: "Sources/BMAHSCore",
            resources: [
                .copy("bmahs.md"),
            ]
        ),
        .testTarget(
            name: "BMAHSCoreTests",
            dependencies: ["BMAHSCore"],
            path: "Tests/BMAHSCoreTests"
        ),
    ]
)
