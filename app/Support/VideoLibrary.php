<?php

namespace App\Support;

use RuntimeException;

final class VideoLibrary
{
    private const DIRECTORY = 'videos';

    private const EXTENSIONS = ['mp4', 'mov', 'avi', 'mkv', 'webm'];

    public static function names(): array
    {
        $directory = base_path(self::DIRECTORY);
        if (! is_dir($directory)) {
            return [];
        }

        $entries = scandir($directory);
        if ($entries === false) {
            throw new RuntimeException("Unable to read the video library directory: {$directory}");
        }

        $names = [];
        foreach ($entries as $name) {
            if (self::resolve($name) !== null) {
                $names[] = $name;
            }
        }

        sort($names, SORT_NATURAL | SORT_FLAG_CASE);

        return $names;
    }

    public static function resolve(string $name): ?string
    {
        if ($name === '' || basename($name) !== $name || str_contains($name, '/') || str_contains($name, '\\')) {
            return null;
        }

        $extension = strtolower(pathinfo($name, PATHINFO_EXTENSION));
        if (! in_array($extension, self::EXTENSIONS, true)) {
            return null;
        }

        $root = realpath(base_path(self::DIRECTORY));
        if ($root === false) {
            return null;
        }

        $path = realpath($root.DIRECTORY_SEPARATOR.$name);
        $rootPrefix = rtrim($root, DIRECTORY_SEPARATOR).DIRECTORY_SEPARATOR;
        if ($path === false
            || ! is_file($path)
            || ! str_starts_with(strtolower($path), strtolower($rootPrefix))) {
            return null;
        }

        return $path;
    }

    public static function mimeType(string $name): string
    {
        return match (strtolower(pathinfo($name, PATHINFO_EXTENSION))) {
            'mp4' => 'video/mp4',
            'mov' => 'video/quicktime',
            'avi' => 'video/x-msvideo',
            'mkv' => 'video/x-matroska',
            'webm' => 'video/webm',
            default => throw new RuntimeException('Unsupported video file type.'),
        };
    }
}
