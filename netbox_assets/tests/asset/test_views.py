from django.test import override_settings

from core.models import ObjectType
from dcim.models import Device, DeviceRole, DeviceType, Manufacturer, Site
from netbox.choices import CSVDelimiterChoices, ImportFormatChoices
from users.models import ObjectPermission
from utilities.exceptions import PermissionsViolation
from utilities.testing import ViewTestCases, post_data

from netbox_assets.models import Asset
from netbox_assets.tests.custom import ModelViewTestCase
from netbox_assets.tests.settings import CONFIG_ALLOW_CREATE_DEVICE_TYPE


class AssetTestCase(
    ModelViewTestCase,
    ViewTestCases.PrimaryObjectViewTestCase,
):
    """
    UI view tests for assets
    """

    model = Asset

    @classmethod
    def setUpTestData(cls):
        Site.objects.create(
            name='site1',
            slug='site1',
            status='active',
        )
        manufacturer1 = Manufacturer.objects.create(
            name='manufacturer1',
            slug='manufacturer1',
        )
        device_type1 = DeviceType.objects.create(
            model='device_type1',
            slug='device_type1',
            manufacturer=manufacturer1,
            u_height=1,
        )
        DeviceRole.objects.create(
            name='role1',
            slug='role1',
            color='9e9e9e',
        )
        asset1 = Asset.objects.create(
            status='stored',
            serial='123',
            device_type=device_type1,
        )
        asset2 = Asset.objects.create(
            status='stored',
            serial='223',
            device_type=device_type1,
        )
        asset3 = Asset.objects.create(
            status='stored',
            serial='323',
            device_type=device_type1,
        )

        cls.form_data = {
            'status': 'stored',
            'serial': '124',
            'device_type': device_type1.pk,
        }
        cls.csv_data = (
            'serial,status,hardware_kind,manufacturer,model_name',
            'csv1,stored,device,manufacturer1,device_type1',
            'csv2,stored,device,manufacturer1,device_type1',
            'csv3,stored,device,manufacturer_csv,device_type_csv',
        )
        cls.csv_update_data = (
            'id,serial,status',
            f'{asset1.pk},133,stored',
            f'{asset2.pk},233,stored',
            f'{asset3.pk},333,stored',
        )
        cls.bulk_edit_data = {
            'status': 'retired',
        }

    @override_settings(EXEMPT_VIEW_PERMISSIONS=['*'])
    def test_assign_device_from_asset(self):
        """
        "Edit Assignment" on the asset page assigns an existing device
        """
        obj_perm = ObjectPermission(
            name='test-device-assign permission', actions=['add', 'change']
        )
        obj_perm.save()
        obj_perm.users.add(self.user)
        obj_perm.object_types.add(ObjectType.objects.get_for_model(self.model))
        obj_perm.object_types.add(ObjectType.objects.get_for_model(Device))

        asset = Asset.objects.create(
            status='stored',
            serial='123assign',
            device_type=DeviceType.objects.first(),
        )
        device = Device.objects.create(
            name='test-device-assign',
            role=DeviceRole.objects.first(),
            device_type=asset.device_type,
            site=Site.objects.first(),
            status='active',
        )

        form_data = {
            'name': 'test-device-assign',
            'device_type': asset.device_type.pk,
            'device': device.pk,
        }

        request = {
            'path': self._get_url('assign', asset),
            'data': post_data(form_data),
        }
        self.assertHttpStatus(self.client.post(**request), 302)

        device.refresh_from_db()
        self.assertEqual(device.assigned_asset, asset)
        asset.refresh_from_db()
        self.assertEqual(asset.status, 'used')

    # csv_data creates manufacturer_csv and device_type_csv, which needs the
    # permissions to add them

    @override_settings(PLUGINS_CONFIG=CONFIG_ALLOW_CREATE_DEVICE_TYPE)
    def test_bulk_import_objects_with_permission(self):
        self.add_permissions('dcim.add_manufacturer', 'dcim.add_devicetype')
        return super().test_bulk_import_objects_with_permission()

    @override_settings(PLUGINS_CONFIG=CONFIG_ALLOW_CREATE_DEVICE_TYPE)
    def test_bulk_import_objects_with_constrained_permission(self):
        self.add_permissions('dcim.add_manufacturer', 'dcim.add_devicetype')
        return super().test_bulk_import_objects_with_constrained_permission()

    #
    # Objects that the import form looks up or creates itself: with the
    # permissions of the user, like the fields of the form
    #

    def import_assets(self, *rows):
        data = {
            'data': '\n'.join(
                ('serial,status,hardware_kind,manufacturer,model_name', *rows)
            ),
            'format': ImportFormatChoices.CSV,
            'csv_delimiter': CSVDelimiterChoices.AUTO,
        }
        return self.client.post(self._get_url('bulk_import'), data)

    def test_bulk_import_hardware_type_not_viewable(self):
        self.add_permissions('netbox_assets.add_asset', 'dcim.view_manufacturer')
        count = Asset.objects.count()

        response = self.import_assets('csv4,stored,device,manufacturer1,device_type1')
        self.assertHttpStatus(response, 200)
        self.assertContains(response, 'Hardware type not found')
        self.assertEqual(Asset.objects.count(), count)

        self.add_permissions('dcim.view_devicetype')
        response = self.import_assets('csv4,stored,device,manufacturer1,device_type1')
        self.assertHttpStatus(response, 302)
        self.assertEqual(Asset.objects.count(), count + 1)

    @override_settings(
        PLUGINS_CONFIG=CONFIG_ALLOW_CREATE_DEVICE_TYPE, EXEMPT_VIEW_PERMISSIONS=['*']
    )
    def test_bulk_import_create_device_type_without_permission(self):
        self.add_permissions('netbox_assets.add_asset')
        count = Asset.objects.count()
        row = 'csv4,stored,device,manufacturer_new,device_type_new'

        response = self.import_assets(row)
        self.assertHttpStatus(response, 200)
        self.assertContains(
            response,
            'Permission dcim.add_manufacturer is required to create manufacturer',
        )
        self.assertFalse(Manufacturer.objects.filter(name='manufacturer_new').exists())

        # the manufacturer is created, but deleted again with the failed import
        self.add_permissions('dcim.add_manufacturer')
        response = self.import_assets(row)
        self.assertHttpStatus(response, 200)
        self.assertContains(
            response,
            'Permission dcim.add_devicetype is required to create device type',
        )
        self.assertFalse(Manufacturer.objects.filter(name='manufacturer_new').exists())
        self.assertEqual(Asset.objects.count(), count)

        self.add_permissions('dcim.add_devicetype')
        response = self.import_assets(row)
        self.assertHttpStatus(response, 302)
        self.assertEqual(Asset.objects.count(), count + 1)
        self.assertTrue(
            DeviceType.objects.filter(
                manufacturer__name='manufacturer_new', model='device_type_new'
            ).exists()
        )

    @override_settings(
        PLUGINS_CONFIG=CONFIG_ALLOW_CREATE_DEVICE_TYPE, EXEMPT_VIEW_PERMISSIONS=['*']
    )
    def test_bulk_import_create_device_type_constrained_permission(self):
        self.add_permissions('netbox_assets.add_asset', 'dcim.add_devicetype')
        obj_perm = ObjectPermission(
            name='Add manufacturer', actions=['add'], constraints={'name': 'other'}
        )
        obj_perm.save()
        obj_perm.users.add(self.user)
        obj_perm.object_types.add(ObjectType.objects.get_for_model(Manufacturer))
        count = Asset.objects.count()

        response = self.import_assets(
            'csv4,stored,device,manufacturer_new,device_type_new'
        )
        self.assertHttpStatus(response, 200)
        self.assertContains(response, PermissionsViolation.message)
        self.assertFalse(Manufacturer.objects.filter(name='manufacturer_new').exists())
        self.assertEqual(Asset.objects.count(), count)

    @override_settings(PLUGINS_CONFIG=CONFIG_ALLOW_CREATE_DEVICE_TYPE)
    def test_bulk_import_create_device_type_manufacturer_not_viewable(self):
        # an existing manufacturer that the user may not view is not created
        # again, and no device type is created for it
        self.add_permissions(
            'netbox_assets.add_asset',
            'dcim.add_manufacturer',
            'dcim.add_devicetype',
            'dcim.view_devicetype',
        )
        count = Asset.objects.count()

        response = self.import_assets(
            'csv4,stored,device,manufacturer1,device_type_new'
        )
        self.assertHttpStatus(response, 200)
        self.assertEqual(
            Manufacturer.objects.filter(name__iexact='manufacturer1').count(), 1
        )
        self.assertFalse(DeviceType.objects.filter(model='device_type_new').exists())
        self.assertEqual(Asset.objects.count(), count)


class AssetBulkAddTestCase(
    ModelViewTestCase,
    ViewTestCases.CreateMultipleObjectsViewTestCase,
):
    """
    Tests for /plugins/assets/assets/bulk-add/
    """

    model = Asset

    @classmethod
    def setUpTestData(cls):
        manufacturer1 = Manufacturer.objects.create(
            name='manufacturer1',
            slug='manufacturer1',
        )
        device_type1 = DeviceType.objects.create(
            model='device_type1',
            slug='device_type1',
            manufacturer=manufacturer1,
            u_height=1,
        )

        cls.bulk_create_data = {
            'count': 3,
            'status': 'stored',
            'device_type': device_type1.pk,
        }

    def _get_url(self, action, instance=None):
        # CreateMultipleObjectsViewTestCase uses the 'add' view, the plugin uses 'bulk_add'
        if action == 'add':
            action = 'bulk_add'
        return super()._get_url(action, instance)

    def test_create_multiple_objects_addanother(self):
        # NetBox 4.7.2+ treats device_type/module_type as the parent object of
        # device components. For assets it is an ordinary field, so the check
        # does not apply.
        self.skipTest('device_type is not a parent object for assets')

    def test_bulk_create_objects_with_asset_tag_pattern(self):
        obj_perm = ObjectPermission(name='test-asset-bulk-add-pattern', actions=['add'])
        obj_perm.save()
        obj_perm.users.add(self.user)
        obj_perm.object_types.add(ObjectType.objects.get_for_model(self.model))

        form_data = {
            'count': 3,
            'pattern': 'ASSET-[001-003]',
            'status': 'stored',
            'device_type': DeviceType.objects.first().pk,
        }
        request = {
            'path': self._get_url('add'),
            'data': post_data(form_data),
        }
        self.assertHttpStatus(self.client.post(**request), 302)

        self.assertEqual(
            list(
                Asset.objects.order_by('asset_tag').values_list('asset_tag', flat=True)
            ),
            ['ASSET-1', 'ASSET-2', 'ASSET-3'],
        )
