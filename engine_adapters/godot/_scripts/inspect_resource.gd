extends SceneTree


func _init() -> void:
	call_deferred("_inspect")


func _inspect() -> void:
	var resource_path := OS.get_environment("A3GAME_GODOT_RESOURCE")
	var report_path := OS.get_environment("A3GAME_GODOT_INSPECT_REPORT")
	var report := {
		"schema_version": "gamefactory3a.godot.resource_inspection.v1",
		"ok": false,
		"resource_path": resource_path,
		"resource_class": "",
		"is_packed_scene": false,
		"is_animation_library": false,
		"is_animation": false,
		"is_texture_2d": false,
		"is_audio_stream": false,
		"is_material": false,
		"is_sprite_frames": false,
		"is_tileset": false,
		"instantiable": false,
		"nodes": [],
		"animations": [],
		"animation_details": [],
		"skeletons": [],
		"skinned_meshes": [],
		"sprite_frames": {},
		"tilesets": [],
		"animated_sprites": [],
		"error": "",
	}
	var resource = load(resource_path)
	if resource == null:
		report["error"] = "Resource could not be loaded"
	else:
		report["resource_class"] = resource.get_class()
		report["is_packed_scene"] = resource is PackedScene
		report["is_animation_library"] = resource is AnimationLibrary
		report["is_animation"] = resource is Animation
		report["is_texture_2d"] = resource is Texture2D
		report["is_audio_stream"] = resource is AudioStream
		report["is_material"] = resource is Material
		report["is_sprite_frames"] = resource is SpriteFrames
		report["is_tileset"] = resource is TileSet
		if resource is PackedScene:
			var instance: Node = resource.instantiate()
			if instance == null:
				report["error"] = "PackedScene could not be instantiated"
			else:
				report["ok"] = true
				report["instantiable"] = true
				_collect_scene(instance, report, ".", instance)
				instance.free()
		elif resource is AnimationLibrary:
			report["ok"] = true
			_collect_animation_library(resource, report, "", ".", null, null)
		elif resource is Animation:
			report["ok"] = true
			_collect_animation(resource, report, "", resource_path.get_file(), ".", null, null)
		elif resource is SpriteFrames:
			report["ok"] = true
			report["sprite_frames"] = _describe_sprite_frames(resource)
		elif resource is TileSet:
			report["ok"] = true
			report["tilesets"].append(_describe_tileset(resource))
		else:
			report["ok"] = true
	_write_report(report_path, report)
	quit(0 if bool(report["ok"]) else 1)


func _collect_scene(node: Node, report: Dictionary, relative_path: String, scene_root: Node) -> void:
	report["nodes"].append({"name": node.name, "class": node.get_class(), "path": relative_path})
	if node is Skeleton3D:
		var bones: Array[String] = []
		for bone_index in node.get_bone_count():
			bones.append(str(node.get_bone_name(bone_index)))
		report["skeletons"].append({
			"path": relative_path,
			"bone_count": node.get_bone_count(),
			"bones": bones,
		})
	if node is MeshInstance3D:
		var skin = node.get("skin")
		var skeleton_path = str(node.get("skeleton"))
		var resolved_skeleton_path := ""
		var skeleton_resolved := false
		if not skeleton_path.is_empty():
			var skeleton_target: Node = node.get_node_or_null(NodePath(skeleton_path))
			if skeleton_target is Skeleton3D:
				resolved_skeleton_path = str(scene_root.get_path_to(skeleton_target))
				skeleton_resolved = skeleton_target.get_bone_count() > 0
		if skin != null or not skeleton_path.is_empty():
			report["skinned_meshes"].append({
				"path": relative_path,
				"skeleton": skeleton_path,
				"skeleton_path": resolved_skeleton_path,
				"skeleton_resolved": skeleton_resolved,
				"has_skin": skin != null,
			})
	if node is AnimationPlayer:
		for library_name in node.get_animation_library_list():
			var library: AnimationLibrary = node.get_animation_library(library_name)
			_collect_animation_library(library, report, str(library_name), relative_path, node, scene_root)
	if node is AnimatedSprite2D:
		# A sprite sheet's animations live on SpriteFrames, not AnimationPlayer, so
		# they are invisible to the animation collection above.
		var frames_resource: SpriteFrames = node.sprite_frames
		report["animated_sprites"].append({
			"path": relative_path,
			"animation": node.animation,
			"autoplay": node.autoplay,
			"has_sprite_frames": frames_resource != null,
			"animation_count": frames_resource.get_animation_names().size() if frames_resource != null else 0,
			"animation_names": Array(frames_resource.get_animation_names()) if frames_resource != null else [],
		})
	if node is TileMapLayer:
		var layer_tileset: TileSet = node.tile_set
		report["tilesets"].append({
			"path": relative_path,
			"attached": layer_tileset != null,
			"source_count": layer_tileset.get_source_count() if layer_tileset != null else 0,
			"used_cells": node.get_used_cells().size(),
		})
	for child in node.get_children():
		var child_path := str(child.name) if relative_path == "." else relative_path.path_join(str(child.name))
		_collect_scene(child, report, child_path, scene_root)


func _describe_sprite_frames(frames: SpriteFrames) -> Dictionary:
	# Numbers, not just names: the caller compares these against the sprite
	# manifest, and a name list alone cannot show that a direction lost frames.
	var animation_names: Array[String] = []
	var animation_frame_counts: Dictionary = {}
	var animation_fps: Dictionary = {}
	for animation_name in frames.get_animation_names():
		animation_names.append(str(animation_name))
		animation_frame_counts[str(animation_name)] = frames.get_frame_count(animation_name)
		animation_fps[str(animation_name)] = frames.get_animation_speed(animation_name)
	return {
		"animation_count": animation_names.size(),
		"animation_names": animation_names,
		"animation_frame_counts": animation_frame_counts,
		"animation_fps": animation_fps,
	}


func _describe_tileset(tileset: TileSet) -> Dictionary:
	var sources: Array[Dictionary] = []
	var tileset_tile_count := 0
	for source_index in tileset.get_source_count():
		var source_id := tileset.get_source_id(source_index)
		var source := tileset.get_source(source_id)
		var source_tile_count := 0
		if source is TileSetAtlasSource:
			source_tile_count = source.get_tiles_count()
		sources.append({
			"source_id": source_id,
			"class": source.get_class() if source != null else "",
			"tile_count": source_tile_count,
		})
		tileset_tile_count += source_tile_count
	return {
		"path": ".",
		"attached": true,
		"source_count": tileset.get_source_count(),
		"tile_count": tileset_tile_count,
		"tile_size": {"x": tileset.tile_size.x, "y": tileset.tile_size.y},
		"sources": sources,
	}


func _collect_animation_library(library: AnimationLibrary, report: Dictionary, library_name: String, player_path: String, player: AnimationPlayer, scene_root: Node) -> void:
	for animation_name in library.get_animation_list():
		var animation: Animation = library.get_animation(animation_name)
		_collect_animation(animation, report, library_name, str(animation_name), player_path, player, scene_root)


func _collect_animation(animation: Animation, report: Dictionary, library_name: String, animation_name: String, player_path: String, player: AnimationPlayer, scene_root: Node) -> void:
	var tracks: Array[Dictionary] = []
	for track_index in animation.get_track_count():
		var track_path: NodePath = animation.track_get_path(track_index)
		var path := str(track_path)
		var node_path := str(track_path.get_concatenated_names())
		var bone := str(track_path.get_subname(0)) if track_path.get_subname_count() > 0 else ""
		var target_class := ""
		var targets_skeleton_bone := false
		if player != null and scene_root != null:
			var animation_root: Node = player.get_node_or_null(player.get_root_node())
			if animation_root != null:
				var target: Node = animation_root.get_node_or_null(NodePath(node_path))
				if target != null:
					node_path = str(scene_root.get_path_to(target))
					target_class = target.get_class()
					targets_skeleton_bone = target is Skeleton3D and not bone.is_empty() and target.find_bone(bone) >= 0
		tracks.append({
			"path": path,
			"node_path": node_path,
			"bone": bone,
			"type": int(animation.track_get_type(track_index)),
			"target_class": target_class,
			"targets_skeleton_bone": targets_skeleton_bone,
		})
	report["animations"].append(animation_name)
	report["animation_details"].append({
		"player_path": player_path,
		"library": library_name,
		"name": animation_name,
		"length": animation.length,
		"track_count": animation.get_track_count(),
		"tracks": tracks,
	})


func _write_report(path: String, report: Dictionary) -> void:
	if path.is_empty():
		return
	var file := FileAccess.open(path, FileAccess.WRITE)
	if file != null:
		file.store_string(JSON.stringify(report, "  "))
